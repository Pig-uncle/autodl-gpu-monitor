"""Local-only Chinese control panel. Run with python main.py."""
import argparse
import hashlib
import json
import re
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import time
import webbrowser

_CLIENT_DISCONNECT_ERRORS = (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)


def _web_file(name):
    candidates = [Path(__file__).resolve().parent / 'web' / name]
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        candidates.insert(0, Path(meipass) / 'web' / name)
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]

from login_helper import (AUTH_PATH, load_authorization, login_and_update_config,
                          send_phone_code, phone_login)
from monitor import (AutoDL, CONFIG_PATH, JOURNAL, LOCAL, ROOT, Monitor,
                     atomic_json, load_config, validate_config, clone_source, GIB)
from order_history import list_history
from update_checker import ReleaseChecker
from colab_monitor import ColabMonitor
import wechat_notify


class App:
    def __init__(self):
        self.monitor = Monitor()
        self.colab_monitor = ColabMonitor(LOCAL)
        self.updates = ReleaseChecker(LOCAL / 'update-settings.json')
        self.last_platform = 'autodl'
        self.lock = threading.RLock()
        self.login_status = 'idle'
        self.login_message = ''
        self.login_thread = None
        self.login_cancel = threading.Event()
        self.account_cache = None
        self.account_cached_at = 0
        try:
            self.colab_monitor.set_auto_keepalive(
                bool(self.config('colab').get('colab_keep_alive', True))
            )
        except Exception:
            pass
        self.account_lock = threading.Lock()

    def account(self, force=False):
        with self.account_lock:
            if force or not self.account_cache or time.monotonic() - self.account_cached_at > 30:
                self.account_cache = AutoDL().account()
                self.account_cached_at = time.monotonic()
            return self.account_cache

    def task_active(self):
        return (self.monitor.snapshot()['active']
                or self.colab_monitor.snapshot()['active'])

    def start_task(self, config):
        with self.lock:
            if self.task_active():
                raise ValueError('已有平台正在运行，请先停止当前任务')
            self.last_platform = config['platform']
            if config['platform'] == 'colab':
                self.colab_monitor.start(config)
            else:
                self.monitor.start(config)

    def task_status(self):
        autodl = self.monitor.snapshot()
        colab = self.colab_monitor.snapshot()
        tasks = {'autodl': autodl, 'colab': colab}
        active_platform = next((name for name, task in tasks.items() if task['active']), None)
        selected_platform = active_platform or self.last_platform
        selected = dict(tasks[selected_platform])
        selected.update(platform=selected_platform,
                        active=active_platform is not None,
                        active_platform=active_platform, tasks=tasks)
        return selected

    def config(self, platform):
        if platform == 'autodl':
            if CONFIG_PATH.exists():
                raw = json.loads(CONFIG_PATH.read_text(encoding='utf-8-sig'))
                raw['platform'] = 'autodl'
                return validate_config(raw, allow_missing_instance=True)
            return load_config()
        if platform != 'colab':
            raise ValueError('请选择有效的平台')
        path = LOCAL / 'colab-config.json'
        if path.exists():
            raw = json.loads(path.read_text(encoding='utf-8-sig'))
        elif CONFIG_PATH.exists():
            raw = json.loads(CONFIG_PATH.read_text(encoding='utf-8-sig'))
        else:
            raw = {}
        raw['platform'] = 'colab'
        return validate_config(raw, allow_missing_instance=True)

    def save_config(self, platform, raw):
        raw = dict(raw)
        raw['platform'] = platform
        config = validate_config(raw, allow_missing_instance=True)
        path = CONFIG_PATH if platform == 'autodl' else LOCAL / 'colab-config.json'
        atomic_json(path, config)
        return config

    def stop_task(self, platform=None):
        with self.lock:
            status = self.task_status()
            active_platform = status['active_platform']
            if platform and active_platform and platform != active_platform:
                raise ValueError(f'当前运行的是 {active_platform}，不能停止 {platform} 任务')
            if platform == 'autodl':
                self.monitor.stop()
            elif platform == 'colab':
                self.colab_monitor.stop()
            else:
                self.monitor.stop()
                self.colab_monitor.stop()

    def colab_usage(self):
        return self.colab_monitor.query_usage()

    def colab_auth(self, force=False):
        return self.colab_monitor.auth_status(force=force)

    def start_colab_auth(self):
        return self.colab_monitor.start_auth()

    def complete_colab_auth(self, code):
        return self.colab_monitor.complete_auth(code)

    def logout_colab_auth(self):
        return self.colab_monitor.logout_auth()

    def colab_session_url(self, session, endpoint=None):
        return self.colab_monitor.session_url(session, endpoint=endpoint)

    def start_colab_drivemount(self, session, path='/content/drive'):
        return {'ok': True, 'drivemount': self.colab_monitor.start_drivemount(session, mount_path=path or '/content/drive')}

    def continue_colab_drivemount(self):
        return {'ok': True, 'drivemount': self.colab_monitor.continue_drivemount()}

    def cancel_colab_drivemount(self):
        return {'ok': True, 'drivemount': self.colab_monitor.cancel_drivemount()}

    def stop_colab_session(self, session, endpoint=None):
        self.colab_monitor.stop_session(session, endpoint=endpoint)
        try:
            usage = self.colab_monitor.query_usage()
        except Exception:
            usage = None
        return {'ok': True, 'usage': usage}

    def start_colab_keepalive(self, session, gpu_model=None):
        self.colab_monitor.start_keepalive(session, gpu_model=gpu_model)
        snap = self.colab_monitor.snapshot()
        return {'ok': True, 'keepalive': snap['keepalive'], 'keepalives': snap['keepalives']}

    def stop_colab_keepalive(self, session=None, remote=True):
        self.colab_monitor.stop_keepalive(session=session, remote=remote)
        snap = self.colab_monitor.snapshot()
        return {'ok': True, 'keepalive': snap['keepalive'], 'keepalives': snap['keepalives']}

    def set_colab_auto_keepalive(self, enabled):
        if type(enabled) is not bool:
            raise ValueError('自动保活开关参数无效')
        with self.lock:
            current = self.config('colab')
            current['colab_keep_alive'] = enabled
            self.save_config('colab', current)
            self.colab_monitor.set_auto_keepalive(enabled)
        return {'ok': True, 'auto_keepalive': enabled}

    def login(self):
        with self.lock:
            if self.login_thread and self.login_thread.is_alive():
                return
            if self.task_active():
                raise ValueError('请先停止抢卡，再重新登录')
            qr = LOCAL / 'login-qr.png'
            if qr.exists():
                qr.unlink()
            self.login_status = 'waiting'
            self.login_message = '正在生成二维码'
            self.login_cancel.clear()
            def run():
                try:
                    login_and_update_config(open_qr=False, cancel_event=self.login_cancel)
                    self.login_status = 'success'
                    self.login_message = '登录成功'
                    self.account_cached_at = 0
                except Exception:
                    self.login_status = 'idle' if self.login_cancel.is_set() else 'error'
                    self.login_message = '登录已取消' if self.login_cancel.is_set() else '登录未完成或二维码过期，请重试'
            self.login_thread = threading.Thread(target=run, daemon=True)
            self.login_thread.start()


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def allowed(self):
            hosts = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
            if self.headers.get('Host') not in hosts:
                return False
            origin = self.headers.get('Origin')
            if origin and origin not in {'http://' + h for h in hosts}:
                return False
            return True

        def send(self, value, status=200, mime='application/json; charset=utf-8'):
            if not isinstance(value, bytes):
                value = json.dumps(value, ensure_ascii=False).encode('utf-8')
            try:
                self.send_response(status)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(len(value)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('X-Frame-Options', 'DENY')
                self.end_headers()
                self.wfile.write(value)
            except _CLIENT_DISCONNECT_ERRORS:
                return

        def do_GET(self):
            if not self.allowed():
                return self.send({'error': '仅允许本机访问'}, 403)
            path = self.path.split('?')[0]
            try:
                if path == '/':
                    return self.send(_web_file('index.html').read_bytes(), mime='text/html; charset=utf-8')
                if path == '/api/status':
                    return self.send({**app.task_status(), 'app_id': 'autodl-share-v1', 'app_root': str(ROOT.resolve()), 'logged_in': bool(load_authorization()),
                        'login_status': app.login_status, 'login_message': app.login_message,
                        'qr_ready': app.login_status == 'waiting' and (LOCAL / 'login-qr.png').exists(),
                        'has_order_record': JOURNAL.exists(), 'update': app.updates.snapshot()})
                if path == '/api/config':
                    return self.send(app.config('autodl'))
                if path == '/api/colab-config':
                    return self.send(app.config('colab'))
                if path == '/api/colab-usage':
                    return self.send(app.colab_usage())
                if path == '/api/colab-auth':
                    return self.send(app.colab_auth(force='refresh=1' in self.path))
                if path == '/api/order-history':
                    return self.send({'records': list_history(LOCAL, JOURNAL)})
                if path == '/api/wechat-notification':
                    settings = wechat_notify.load_settings()
                    return self.send({'enabled': settings['enabled'], 'has_token': bool(settings['token'])})
                if path == '/api/account':
                    return self.send(app.account(force='refresh=1' in self.path))
                if path == '/api/qr' and app.login_status == 'waiting':
                    return self.send((LOCAL / 'login-qr.png').read_bytes(), mime='image/png')
                if path == '/api/catalog':
                    api = AutoDL()
                    models = [x['gpu_name'] for x in api.call('GET', 'machine/gpu_type')]
                    regions = api.call('GET', 'region/list')
                    return self.send({'models': models, 'images': api.images(), 'regions': regions})
                return self.send({'error': '未找到'}, 404)
            except _CLIENT_DISCONNECT_ERRORS:
                return
            except Exception as exc:
                return self.send({'error': str(exc)}, 400)

        def do_POST(self):
            if not self.allowed() or not self.headers.get('Content-Type', '').startswith('application/json'):
                return self.send({'error': '请求来源或格式不正确'}, 403)
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 <= length <= 65536:
                    raise ValueError('请求过大')
                raw = json.loads(self.rfile.read(length) or b'{}')
                if not isinstance(raw, dict):
                    raise ValueError('配置格式错误')
                if self.path == '/api/update/check':
                    return self.send({'update': app.updates.request_check()})
                if self.path == '/api/update/channel':
                    return self.send({'update': app.updates.set_channel(raw.get('include_prerelease'))})
                if self.path == '/api/update/later':
                    return self.send({'update': app.updates.defer(raw.get('version'))})
                if self.path == '/api/region-models':
                    return self.send({'models': AutoDL().region_gpu_models(raw.get('regions'))})
                if self.path == '/api/bills':
                    page = raw.get('page', 1)
                    if type(page) is not int or not 1 <= page <= 100000:
                        raise ValueError('账单页码无效')
                    data = AutoDL().call('POST', 'bill/list', {
                        'order_uuid': '', 'sub_name': '', 'date_from': '', 'date_to': '',
                        'page_index': page, 'page_size': 10, 'bill_type': ''})
                    if not isinstance(data, dict) or not isinstance(data.get('list'), list):
                        raise ValueError('平台账单格式异常')
                    fields = ('created_at', 'bill_type', 'bill_sub_type', 'charge_type',
                              'asset', 'pay_by_balance', 'pay_by_voucher', 'order_uuid',
                              'product_uuid', 'runtime_uuid')
                    bills = [{k: row[k] for k in fields if k in row} for row in data['list'] if isinstance(row, dict)]
                    return self.send({'bills': bills, 'page': page, 'max_page': data.get('max_page', 0),
                                      'total': data.get('result_total', 0)})
                if self.path == '/api/order-history/status':
                    uuid = raw.get('uuid')
                    if not isinstance(uuid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{5,100}', uuid):
                        raise ValueError('记录没有可核对的实例 UUID')
                    rows = AutoDL().instances()
                    row = next((item for item in rows if item.get('uuid') == uuid), None)
                    return self.send({'found': bool(row), 'status': row.get('status') if row else None,
                                      'start_mode': row.get('start_mode') if row else None})
                if self.path == '/api/wechat-notification/test':
                    settings = wechat_notify.load_settings()
                    user = AutoDL().call('GET', 'user/detail')
                    wechat_notify.send_message(settings, user.get('id'), 'AutoDL 通知测试',
                                               'GPU 监控', '通知配置测试，请查看微信消息。')
                    return self.send({'ok': True})
                if self.path == '/api/colab-stop-session':
                    return self.send(app.stop_colab_session(raw.get('session'), raw.get('endpoint')))
                if self.path == '/api/colab-session-url':
                    return self.send(app.colab_session_url(raw.get('session'), raw.get('endpoint')))
                if self.path == '/api/colab-drivemount/start':
                    return self.send(app.start_colab_drivemount(raw.get('session'), raw.get('path') or '/content/drive'))
                if self.path == '/api/colab-drivemount/continue':
                    return self.send(app.continue_colab_drivemount())
                if self.path == '/api/colab-drivemount/cancel':
                    return self.send(app.cancel_colab_drivemount())
                if self.path == '/api/colab-auth/start':
                    return self.send(app.start_colab_auth())
                if self.path == '/api/colab-auth/complete':
                    return self.send(app.complete_colab_auth(raw.get('code')))
                if self.path == '/api/colab-auth/logout':
                    return self.send(app.logout_colab_auth())
                if self.path == '/api/colab-keepalive/start':
                    return self.send(app.start_colab_keepalive(raw.get('session'), raw.get('gpu_model')))
                if self.path == '/api/colab-keepalive/stop':
                    return self.send(app.stop_colab_keepalive(session=raw.get('session'), remote=True))
                if self.path == '/api/colab-keepalive/auto':
                    return self.send(app.set_colab_auto_keepalive(raw.get('enabled')))
                with app.lock:
                    if self.path == '/api/wechat-notification':
                        enabled, token, clear = raw.get('enabled'), raw.get('token', ''), raw.get('clear', False)
                        if type(enabled) is not bool or type(clear) is not bool or not isinstance(token, str):
                            raise ValueError('微信通知设置格式错误')
                        account_id = None
                        if not clear and (enabled or token.strip()):
                            account_id = AutoDL().call('GET', 'user/detail').get('id')
                        wechat_notify.save_settings(enabled, token, account_id, clear)
                        return self.send({'ok': True})
                    if self.path in {'/api/config', '/api/colab-config', '/api/start'}:
                        if app.task_active():
                            raise ValueError('已有平台正在运行，请先停止当前任务')
                        if app.login_thread and app.login_thread.is_alive():
                            raise ValueError('请先完成扫码登录')
                        platform = ('colab' if self.path == '/api/colab-config'
                                    else raw.get('platform', 'autodl'))
                        if self.path == '/api/config':
                            platform = 'autodl'
                        if platform not in {'autodl', 'colab'}:
                            raise ValueError('请选择有效的平台')
                        c = app.save_config(platform, raw)
                        if self.path == '/api/start':
                            if c['platform'] == 'autodl' and not load_authorization():
                                raise ValueError('请先扫码登录')
                            app.start_task(c)
                        return self.send({'ok': True})
                    if self.path == '/api/stop':
                        platform = raw.get('platform')
                        if platform is not None and platform not in {'autodl', 'colab'}:
                            raise ValueError('请选择有效的平台')
                        app.stop_task(platform)
                        return self.send({'ok': True})
                    if self.path == '/api/shutdown':
                        self.send({'ok': True})
                        callback = getattr(self.server, 'on_external_shutdown', None)
                        def _trigger():
                            self.server.shutdown()
                            if callable(callback):
                                callback()
                        threading.Thread(target=_trigger, daemon=True).start()
                        return
                    if self.path == '/api/login':
                        app.login()
                        return self.send({'ok': True})
                    if self.path == '/api/login/cancel':
                        app.login_cancel.set()
                        return self.send({'ok': True})
                    if self.path in {'/api/phone/send-code', '/api/phone/login'}:
                        if app.task_active():
                            raise ValueError('请先停止抢卡，再重新登录')
                        if app.login_thread and app.login_thread.is_alive():
                            raise ValueError('微信扫码登录正在进行，请先关闭并等待二维码过期后再切换')
                        phone, area = raw.get('phone'), raw.get('phone_area')
                        if self.path.endswith('send-code'):
                            send_phone_code(phone, area, raw.get('captcha_verify_param'))
                        else:
                            phone_login(phone, area, raw.get('code'))
                            app.account_cache = None
                            app.account_cached_at = 0
                            app.login_status = 'success'
                            app.login_message = '登录成功'
                        return self.send({'ok': True})
                    if self.path == '/api/inspect':
                        c = validate_config(raw)
                        if c['strategy'] == 'new_only':
                            return self.send({'message': '当前选择只抢新机器，无需检查原实例'})
                        row = AutoDL().instance(c['instance_uuid'])
                        labels = {'running': '运行中', 'shutdown': '已关机', 'starting': '开机中'}
                        size = row.get('expand_data_disk_size', 0) / 1024 ** 3
                        return self.send({'message': f"原实例：{labels.get(row['status'], row['status'])} · {row.get('req_gpu_amount', '?')} 张卡 · 已扩容 {size:g} GB · {row.get('payg_price', 0)/1000:g} 元/小时"})
                    if self.path == '/api/clone/inspect':
                        c = validate_config(raw)
                        if c['creation_method'] != 'clone':
                            raise ValueError('请先选择克隆已有实例')
                        source = clone_source(AutoDL(), c)
                        return self.send({'message': f"克隆源已关机 · 地区 {source['region']} · 已扩容 {source['disk_bytes']/GIB:g} GB · {source['chip_corp']} / {source['cpu_arch']}；配置符合检查条件"})
                    if self.path == '/api/reset-order':
                        if app.task_active():
                            raise ValueError('请先停止抢卡')
                        if JOURNAL.exists():
                            fingerprint = raw.get('fingerprint')
                            if fingerprint is not None and fingerprint != hashlib.sha256(JOURNAL.read_bytes()).hexdigest():
                                raise ValueError('订单记录已变化，请刷新后重新核对')
                            # Retain audit history instead of deleting evidence of a paid order.
                            JOURNAL.rename(LOCAL / f'order-archived-{time.time_ns()}.json')
                        return self.send({'ok': True})
                return self.send({'error': '未找到'}, 404)
            except _CLIENT_DISCONNECT_ERRORS:
                return
            except Exception as exc:
                return self.send({'error': str(exc)}, 400)
    return Handler


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        _, exc, _ = sys.exc_info()
        if isinstance(exc, _CLIENT_DISCONNECT_ERRORS):
            return
        super().handle_error(request, client_address)


def start_background_service(port=18765, platform=None, start_monitor=False,
                             on_external_shutdown=None):
    app = App()
    server = LocalServer(('127.0.0.1', port), make_handler(app))
    server.on_external_shutdown = on_external_shutdown
    try:
        if not CONFIG_PATH.exists():
            atomic_json(CONFIG_PATH, load_config())
        if platform in {'autodl', 'colab'}:
            app.last_platform = platform
        app.updates.start()
        if start_monitor:
            app.start_task(app.config(app.last_platform))
        thread = threading.Thread(target=server.serve_forever, name='local-ui-http', daemon=True)
        thread.start()
        return {'app': app, 'server': server, 'thread': thread, 'url': f'http://127.0.0.1:{port}'}
    except Exception:
        app.updates.stop()
        server.server_close()
        raise


def stop_background_service(handle):
    if not handle:
        return
    server = handle['server']
    app = handle['app']
    thread = handle['thread']
    try:
        server.shutdown()
    except Exception:
        pass
    if thread and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=3)
    app.updates.stop()
    try:
        app.monitor.stop()
        app.colab_monitor.stop()
        app.colab_monitor.cancel_drivemount()
        app.colab_monitor.stop_keepalive(remote=False)
    finally:
        try:
            server.server_close()
        except Exception:
            pass


def main():
    parser = argparse.ArgumentParser(description='AutoDL 自动开机 / 抢卡控制台')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--start-monitor', action='store_true')
    parser.add_argument('--colab', action='store_true',
                        help='启动时切换到 Colab 模式')
    parser.add_argument('--autodl', action='store_true',
                        help='启动时切换到 AutoDL 模式')
    args = parser.parse_args()
    app = App()
    server = LocalServer(('127.0.0.1', args.port), make_handler(app))
    try:
        if not CONFIG_PATH.exists():
            atomic_json(CONFIG_PATH, load_config())
        if args.colab:
            app.last_platform = 'colab'
        elif args.autodl:
            app.last_platform = 'autodl'
        app.updates.start()
        url = f'http://127.0.0.1:{args.port}'
        print('=' * 60, flush=True)
        print('  AutoDL + Colab 抢卡控制台已启动', flush=True)
        print('=' * 60, flush=True)
        print(f'  控制台网址：{url}', flush=True)
        print('  [接下来请这样做]', flush=True)
        if not args.no_browser:
            print('    1. 浏览器将自动打开上方网址（如未弹出，请手动复制到浏览器打开）', flush=True)
        else:
            print('    1. 请在浏览器中打开上方网址进入控制台', flush=True)
        print('    2. 在网页内按「第 1 步 → 第 4 步」登录、配置并启动抢卡', flush=True)
        print('    3. 抢卡期间请保持本窗口开启（可最小化，关闭窗口会停止监控）', flush=True)
        print('    4. 如需退出服务，直接关闭本窗口或按 Ctrl+C', flush=True)
        print('=' * 60, flush=True)
        if args.start_monitor:
            app.start_task(app.config(app.last_platform))
        if not args.no_browser:
            webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.updates.stop()
        try:
            app.monitor.stop()
            app.colab_monitor.stop()
            app.colab_monitor.stop_keepalive(remote=False)
        finally:
            server.server_close()


if __name__ == '__main__':
    main()
