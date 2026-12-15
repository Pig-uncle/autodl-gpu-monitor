"""Colab GPU allocation, usage inspection, OAuth login, and keep-alive via bundled Colab CLI."""
import codecs
import copy
import importlib.resources
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from urllib.parse import urlparse

import requests


ROOT = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent
GPU_MODELS = ('T4', 'L4', 'G4', 'H100', 'A100')
RETRY_SECONDS = 5
ALLOCATE_TIMEOUT = 120
KEEPALIVE_INTERVAL = 60
_VALID_ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,128}$')
_ANSI_RE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
_KEEPALIVE_START_CODE = """
import os, subprocess, sys
pid_file = '/tmp/gpu_monitor_keepalive.pid'
if os.path.exists(pid_file):
    try:
        old_pid = int(open(pid_file).read().strip())
        os.kill(old_pid, 0)
    except (OSError, ValueError):
        pass
    else:
        print(f'keepalive running pid={old_pid}')
        raise SystemExit(0)
loop_code = '''import os, time
with open('/tmp/gpu_monitor_keepalive.pid', 'w') as fh:
    fh.write(str(os.getpid()))
try:
    import torch
except Exception:
    torch = None
while True:
    try:
        if torch is not None and torch.cuda.is_available():
            x = torch.ones((64, 64), device='cuda')
            _ = (x @ x).sum().item()
            del x
        else:
            _ = sum(i * i for i in range(1000))
    except Exception:
        pass
    time.sleep(30)
'''
proc = subprocess.Popen(
    [sys.executable, '-c', loop_code],
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
    start_new_session=True,
    close_fds=True,
)
print(f'keepalive started pid={proc.pid}')
""".strip()
_KEEPALIVE_STOP_CODE = """
import os, signal
pid_file = '/tmp/gpu_monitor_keepalive.pid'
if os.path.exists(pid_file):
    try:
        pid = int(open(pid_file).read().strip())
        os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass
    try:
        os.remove(pid_file)
    except OSError:
        pass
print('keepalive stopped')
""".strip()


class ColabMonitor:
    def __init__(self, log_dir, allocate_timeout=ALLOCATE_TIMEOUT,
                 keepalive_interval=KEEPALIVE_INTERVAL):
        self.log_dir = log_dir
        self.allocate_timeout = allocate_timeout
        self.keepalive_interval = keepalive_interval
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.thread = None
        self.process = None
        self.keepalives = {}
        self._last_keepalive_session = None
        self._last_keepalive_status = {
            'active': False, 'phase': 'idle', 'session': None,
            'gpu_model': None, 'remote_pid': None, 'last_ping_at': None,
            'busy': False, 'message': '尚未开启后台保活',
        }
        self.auto_keepalive = True
        self.usage_info = None
        self._last_skip_reason = None
        self._pending_oauth_flow = None
        self._auth_cache = None
        self._auth_checked_at = 0.0
        self._drivemount_proc = None
        self._drivemount_thread = None
        self._drivemount_cancel = threading.Event()
        self.drivemount_status = {
            'active': False, 'phase': 'idle', 'session': None,
            'path': '/content/drive', 'auth_url': None,
            'message': '', 'output': '',
        }
        self.mounted_drives = self._load_mounted_drives()
        self.status = {'platform': 'colab', 'phase': 'idle', 'message': '等待开始',
                       'attempts': 0, 'started_at': None, 'result': None, 'logs': []}

    def _mounted_drives_file(self):
        return Path(self.log_dir) / 'colab-drives.json'

    def _load_mounted_drives(self):
        path = self._mounted_drives_file()
        try:
            if not path.is_file():
                return {}
            raw = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(raw, dict):
                return {}
            result = {}
            for sess, item in raw.items():
                if not isinstance(sess, str) or not _VALID_ID_RE.fullmatch(sess):
                    continue
                if isinstance(item, dict):
                    mount_path = item.get('path')
                    if not isinstance(mount_path, str) or not mount_path.startswith('/'):
                        mount_path = '/content/drive'
                    mounted_at = item.get('mounted_at')
                    result[sess] = {
                        'path': mount_path,
                        'mounted_at': float(mounted_at) if isinstance(mounted_at, (int, float)) else 0.0,
                    }
            return result
        except (OSError, ValueError, TypeError):
            return {}

    def _save_mounted_drives_locked(self):
        path = self._mounted_drives_file()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(self.mounted_drives, ensure_ascii=False, indent=2),
                encoding='utf-8',
            )
        except OSError:
            pass

    def _record_mounted_drive(self, session, mount_path):
        with self.lock:
            self.mounted_drives[session] = {
                'path': mount_path or '/content/drive',
                'mounted_at': time.time(),
            }
            self._save_mounted_drives_locked()

    def _remove_mounted_drive(self, session):
        with self.lock:
            if session in self.mounted_drives:
                self.mounted_drives.pop(session, None)
                self._save_mounted_drives_locked()

    @staticmethod
    def _colab_history_dir():
        return Path.home() / '.config' / 'colab-cli' / 'history'

    @classmethod
    def _detect_drive_mount_from_history(cls, session):
        if not isinstance(session, str) or not _VALID_ID_RE.fullmatch(session):
            return None
        hist_path = cls._colab_history_dir() / f'{session}.jsonl'
        try:
            if not hist_path.is_file():
                return None
            lines = hist_path.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError:
            return None
        pending_path = None
        mounted = None
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            etype = event.get('event_type')
            if etype == 'session_terminated':
                pending_path = None
                mounted = None
            elif etype == 'automation' and event.get('op') == 'drivemount':
                p = event.get('path')
                pending_path = p if isinstance(p, str) and p.startswith('/') else '/content/drive'
            elif etype == 'automation_result' and event.get('op') == 'drivemount':
                outputs = event.get('outputs')
                if not isinstance(outputs, list):
                    continue
                has_error = any(
                    isinstance(out, dict) and out.get('output_type') == 'error'
                    for out in outputs
                )
                if has_error:
                    continue
                texts = ''.join(
                    out.get('text', '')
                    for out in outputs
                    if isinstance(out, dict) and isinstance(out.get('text'), str)
                ).lower()
                if 'mounted at' in texts or 'already mounted' in texts:
                    mounted = {
                        'path': pending_path or '/content/drive',
                        'mounted_at': time.time(),
                    }
        return mounted

    @property
    def keepalive_thread(self):
        with self.lock:
            if self._last_keepalive_session and self._last_keepalive_session in self.keepalives:
                return self.keepalives[self._last_keepalive_session]['thread']
            for entry in reversed(list(self.keepalives.values())):
                return entry['thread']
            return None

    def _keepalive_summary_locked(self):
        items = {}
        active_sessions = []
        active_statuses = []
        for sess, entry in self.keepalives.items():
            st = copy.deepcopy(entry['status'])
            is_alive = bool(entry['thread'] and entry['thread'].is_alive())
            st['active'] = is_alive
            items[sess] = st
            if is_alive:
                active_sessions.append(sess)
                active_statuses.append(st)
        if len(active_statuses) == 1:
            st = active_statuses[0]
            summary = copy.deepcopy(st)
            summary['sessions'] = list(active_sessions)
            summary['count'] = 1
        elif len(active_statuses) > 1:
            busy_count = sum(1 for st in active_statuses if st.get('busy'))
            pings = [st['last_ping_at'] for st in active_statuses if st.get('last_ping_at')]
            busy_note = f'（其中 {busy_count} 台内核忙碌，任务结束后自动恢复）' if busy_count else ''
            summary = {
                'active': True,
                'phase': 'running',
                'session': active_sessions[0],
                'sessions': list(active_sessions),
                'count': len(active_sessions),
                'gpu_model': None,
                'remote_pid': None,
                'last_ping_at': max(pings) if pings else None,
                'busy': busy_count == len(active_statuses),
                'message': f'已同时保活 {len(active_sessions)} 台机器{busy_note}（每 {int(self.keepalive_interval)} 秒检查，不阻塞内核）。',
            }
        else:
            summary = copy.deepcopy(self._last_keepalive_status)
            summary['active'] = False
            summary['sessions'] = []
            summary['count'] = 0
        summary['auto'] = self.auto_keepalive
        return summary, items

    def snapshot(self):
        with self.lock:
            data = copy.deepcopy(self.status)
            data['active'] = bool(self.thread and self.thread.is_alive())
            keepalive, keepalives = self._keepalive_summary_locked()
            data['keepalive'] = keepalive
            data['keepalives'] = keepalives
            data['auto_keepalive'] = self.auto_keepalive
            data['usage'] = copy.deepcopy(self.usage_info)
            data['colab_auth'] = copy.deepcopy(self._auth_cache)
            dm = copy.deepcopy(self.drivemount_status)
            dm['active'] = bool(self._drivemount_thread and self._drivemount_thread.is_alive())
            data['drivemount'] = dm
            data['mounted_drives'] = copy.deepcopy(self.mounted_drives)
            return data

    def set_auto_keepalive(self, enabled):
        if type(enabled) is not bool:
            raise ValueError('自动保活开关参数无效')
        with self.lock:
            self.auto_keepalive = enabled
        return enabled

    def log(self, text):
        line = {'time': time.strftime('%H:%M:%S'), 'text': str(text)}
        with self.lock:
            self.status['message'] = line['text']
            self.status['logs'].append(line)
            self.status['logs'] = self.status['logs'][-300:]
        self.log_dir.mkdir(exist_ok=True)
        with (self.log_dir / 'monitor.log').open('a', encoding='utf-8') as stream:
            stream.write(f"{time.strftime('%Y-%m-%d')} {line['time']} {line['text']}\n")

    def phase(self, phase):
        with self.lock:
            self.status['phase'] = phase

    def start(self, config):
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise ValueError('自动任务正在运行，请先停止后再修改配置')
            self.stop_event.clear()
            self.auto_keepalive = bool(config.get('colab_keep_alive', True))
            self.status.update(platform='colab', phase='checking', attempts=0,
                               started_at=time.time(), result=None, logs=[])
            self.thread = threading.Thread(
                target=self._run,
                args=(copy.deepcopy(config['colab_gpu_models']), 'auto'),
                name='colab-gpu-monitor', daemon=True)
            self.thread.start()

    def stop(self):
        self.stop_event.set()
        with self.lock:
            process = self.process
            idle = not (self.thread and self.thread.is_alive())
            if idle and self.status['phase'] not in {'success', 'error'}:
                self.status['phase'] = 'stopped'
        if process and process.poll() is None:
            process.terminate()
        if idle and self.status['phase'] == 'stopped':
            self.log('Colab 自动抢卡已停止。')

    @staticmethod
    def _strip_ansi(text):
        return _ANSI_RE.sub('', text)

    @staticmethod
    def _cli_env(extra=None):
        env = os.environ.copy()
        env['COLUMNS'] = '200'
        env['PYTHONUTF8'] = '1'
        env['PYTHONIOENCODING'] = 'utf-8'
        if extra:
            env.update(extra)
        return env

    @classmethod
    def _colab_command(cls, *args):
        if getattr(sys, 'frozen', False):
            exe = ROOT / 'colab-cli.exe'
            if exe.exists():
                return [str(exe), *args]
        entry = ROOT / 'colab_cli_entry.py'
        return [sys.executable, str(entry), *args]

    @classmethod
    def _allocate_command(cls, model, session):
        if model not in GPU_MODELS:
            raise ValueError('Colab GPU 型号无效')
        return cls._colab_command('new', '--session', session, '--gpu', model)

    @staticmethod
    def _load_colab_oauth_config():
        config_res = importlib.resources.files('colab_cli').joinpath('oauth_config.json')
        if not config_res.is_file():
            raise ValueError('内置 Colab OAuth 配置文件缺失，请重新安装程序。')
        return json.loads(config_res.read_text(encoding='utf-8'))

    @staticmethod
    def _fetch_google_email(access_token):
        if not access_token:
            return None
        try:
            resp = requests.get(
                'https://www.googleapis.com/oauth2/v3/userinfo',
                headers={'Authorization': f'Bearer {access_token}'},
                timeout=6,
            )
            if resp.status_code == 200:
                data = resp.json()
                return data.get('email') if isinstance(data, dict) else None
        except Exception:
            pass
        return None

    def auth_status(self, force=False):
        with self.lock:
            if not force and self._auth_cache is not None and (time.monotonic() - self._auth_checked_at) < 60:
                return copy.deepcopy(self._auth_cache)

        result = {'logged_in': False, 'email': None, 'message': '尚未登录 Google Colab'}
        try:
            from colab_cli import auth as colab_auth
            from google.auth.transport.requests import Request as GoogleRequest
            from google.oauth2.credentials import Credentials

            token_json = colab_auth._get_token_from_keyring()
            if token_json:
                creds = Credentials.from_authorized_user_info(
                    json.loads(token_json), colab_auth.PUBLIC_SCOPES
                )
                if creds and creds.expired and creds.refresh_token:
                    try:
                        creds.refresh(GoogleRequest())
                        colab_auth._save_token_to_keyring(creds.to_json())
                    except Exception:
                        creds = None
                if creds and creds.valid:
                    email = self._fetch_google_email(getattr(creds, 'token', None))
                    result = {
                        'logged_in': True,
                        'email': email,
                        'message': f'已登录 Google Colab（{email}）' if email else '已登录 Google Colab',
                    }
        except Exception as exc:
            result = {'logged_in': False, 'email': None, 'message': f'检测 Colab 登录状态失败：{exc}'}

        with self.lock:
            self._auth_cache = copy.deepcopy(result)
            self._auth_checked_at = time.monotonic()
        return result

    def start_auth(self):
        try:
            from colab_cli import auth as colab_auth
            from google_auth_oauthlib.flow import InstalledAppFlow
        except ImportError as exc:
            raise ValueError('内置 Google Colab CLI 未安装，无法发起登录授权。') from exc

        client_config = self._load_colab_oauth_config()
        flow = InstalledAppFlow.from_client_config(client_config, colab_auth.PUBLIC_SCOPES)
        flow.redirect_uri = colab_auth.REMOTE_REDIRECT_URI
        auth_url, _ = flow.authorization_url(prompt='consent', token_usage='remote')
        with self.lock:
            self._pending_oauth_flow = flow
        return {'auth_url': auth_url}

    def complete_auth(self, code):
        if not isinstance(code, str) or not code.strip():
            raise ValueError('请粘贴 Google 页面显示的授权码')
        with self.lock:
            flow = self._pending_oauth_flow
        if flow is None:
            raise ValueError('请先点击「获取授权链接」打开 Google 授权页面')
        try:
            from colab_cli import auth as colab_auth
            flow.fetch_token(code=code.strip())
            colab_auth._save_token_to_keyring(flow.credentials.to_json())
        except Exception as exc:
            raise ValueError(f'Google Colab 授权失败，请核对授权码是否完整或重新获取链接：{exc}') from exc
        with self.lock:
            self._pending_oauth_flow = None
            self._auth_cache = None
            self._auth_checked_at = 0.0
        status = self.auth_status(force=True)
        self.log(status['message'])
        return status

    def logout_auth(self):
        try:
            import keyring
            from colab_cli import auth as colab_auth
            try:
                keyring.delete_password(colab_auth.KEYRING_SERVICE_NAME, colab_auth.KEYRING_USERNAME)
            except Exception:
                pass
        except ImportError:
            pass
        result = {'logged_in': False, 'email': None, 'message': '已退出 Google Colab 登录'}
        with self.lock:
            self._pending_oauth_flow = None
            self._auth_cache = copy.deepcopy(result)
            self._auth_checked_at = time.monotonic()
        self.log('已退出 Google Colab 登录。')
        return result

    def _preflight(self):
        try:
            result = subprocess.run(
                self._colab_command('--help'),
                capture_output=True, stdin=subprocess.DEVNULL,
                env=self._cli_env(), timeout=20, check=False,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError('无法启动内置 Google Colab CLI，请确认程序文件完整。') from exc
        if result.returncode:
            raise ValueError('内置 Google Colab CLI 检查失败，请重新安装程序或执行依赖安装。')
        auth = self.auth_status()
        if not auth.get('logged_in'):
            raise ValueError('尚未登录 Google Colab，请先点击「登录 Google Colab」完成授权。')
        self.log('内置 Google Colab CLI 与登录状态检查通过；不会在预检中申请 GPU。')

    _AUTH_ERROR_TERMS = (
        'oauth', 'credential', 'unauthorized', 'authentication', 'not logged in',
        'enter the authorization code', 'eof when reading a line',
        'access denied', 'check auth access',
    )
    _NETWORK_ERROR_TOKENS = (
        'remotedisconnected', 'remote end closed connection',
        'sslerror', 'ssleoferror', 'unexpected_eof_while_reading',
        'eof occurred in violation of protocol',
        'connectionerror', 'connection aborted', 'connectionreseterror',
        'connection reset by peer', 'connectionrefusederror', 'connection refused',
        'connecttimeout', 'connecttimeouterror', 'connect timed out',
        'newconnectionerror', 'maxretryerror', 'protocolerror',
        'chunkedencodingerror', 'proxyerror', 'unable to connect to proxy',
        'brokenpipeerror', 'broken pipe',
        'nameresolutionerror', 'temporary failure in name resolution',
        'failed to establish a new connection',
    )

    @classmethod
    def _text_variants(cls, text):
        lowered = cls._strip_ansi(text).lower()
        return (re.sub(r'\s+', ' ', lowered), re.sub(r'[\r\n]+', '', lowered))

    @classmethod
    def _is_auth_error(cls, variants):
        return any(term in item for item in variants for term in cls._AUTH_ERROR_TERMS)

    @classmethod
    def _unavailable(cls, output):
        variants = cls._text_variants(output)
        if cls._is_auth_error(variants):
            return False
        tokens = (
            'serviceunavailable', 'service unavailable',
            'badgateway', 'bad gateway',
            'gatewaytimeout', 'gateway timeout',
            'readtimeout', 'read timed out',
            'backend returned http 502',
            'backend returned http 503',
            'backend returned http 504',
            'backendreturnedhttp502',
            'backendreturnedhttp503',
            'backendreturnedhttp504',
            'capacity for this runtime may be temporarily unavailable',
            'capacityforthisruntimemaybetemporarilyunavailable',
        )
        return any(
            'allocation refused (precondition failed)' in item
            or ('backend rejected accelerator' in item
                and ('quota' in item or 'entitlement' in item))
            or ('allocation request' in item and 'timed out' in item)
            or any(token in item for token in tokens)
            for item in variants
        )

    @classmethod
    def _transient_network_error(cls, output):
        variants = cls._text_variants(output)
        if cls._is_auth_error(variants):
            return False
        return any(
            token in item
            for item in variants
            for token in cls._NETWORK_ERROR_TOKENS
        )

    @classmethod
    def _failure_message(cls, output):
        text = cls._strip_ansi(output).strip()
        variants = cls._text_variants(text)
        if cls._is_auth_error(variants):
            message = 'Colab 登录状态异常，请在页面中点击「登录 Google Colab」重新登录授权。'
        else:
            message = 'Colab CLI 申请失败，已停止以避免误判。'
        safe = re.sub(r'(?i)(bearer\s+)[^\s,;]+', r'\1[redacted]', text)
        safe = re.sub(r'(?i)(authorization|token)\s*[:=]\s*[^\s,;]+',
                      r'\1=[redacted]', safe)
        safe = re.sub(r'\b(?:ya29\.|1//)[A-Za-z0-9._~-]+', '[redacted]', safe)
        detail = safe[-500:].strip()
        return f'{message} CLI 输出：{detail}' if detail else message

    def _run_command(self, cmd, timeout, stdin_text=None, stop_event=None,
                     track_process=False, extra_env=None):
        stdin_mode = subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL
        try:
            process = subprocess.Popen(
                cmd, stdin=stdin_mode,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding='utf-8', errors='replace',
                env=self._cli_env(extra_env),
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except OSError as exc:
            raise ValueError(f'启动内置 Google Colab CLI 失败：{exc}') from exc
        if stdin_text is not None:
            try:
                process.stdin.write(stdin_text)
                process.stdin.close()
            except OSError:
                pass
        chunks = []

        def drain():
            try:
                for chunk in iter(lambda: process.stdout.read(4096), ''):
                    chunks.append(chunk)
            except (OSError, ValueError):
                pass

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        if track_process:
            with self.lock:
                self.process = process
        timed_out = False
        cancelled = False
        deadline = time.monotonic() + timeout
        try:
            while process.poll() is None:
                if stop_event is not None:
                    if stop_event.wait(0.25):
                        cancelled = True
                        process.terminate()
                        break
                else:
                    time.sleep(0.1)
                if time.monotonic() >= deadline:
                    timed_out = True
                    process.terminate()
                    break
            if process.poll() is None:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        finally:
            reader.join(timeout=2)
            try:
                if process.stdout:
                    process.stdout.close()
            except OSError:
                pass
            if track_process:
                with self.lock:
                    self.process = None
        output = ''.join(list(chunks))
        return process.returncode, output, timed_out, cancelled

    def _allocate(self, model):
        self._last_skip_reason = None
        session = f'gpu-monitor-{model.lower()}-{int(time.time())}'
        returncode, output, timed_out, cancelled = self._run_command(
            self._allocate_command(model, session), self.allocate_timeout,
            stop_event=self.stop_event, track_process=True,
            extra_env={'COLAB_CLI_ASSIGN_RETRIES': '0'})
        if returncode == 0:
            return session, output
        if cancelled or self.stop_event.is_set():
            return None, output
        if timed_out:
            self._last_skip_reason = 'timeout'
            self.log(f'Colab {model} 单次申请超时（{self.allocate_timeout} 秒），跳过并继续下一型号。')
            return False, output
        if self._unavailable(output):
            return False, output
        if self._transient_network_error(output):
            self._last_skip_reason = 'network'
            self.log(f'Colab {model} 申请时网络/代理连接中断，跳过并继续下一型号。')
            return False, output
        raise ValueError(f'申请 {model}：{self._failure_message(output)}')

    @classmethod
    def _parse_usage_and_sessions(cls, output):
        clean = cls._strip_ansi(output)
        rc_match = re.search(r'__COLAB_RC__:(\d+):(\d+)', clean)
        usage_rc = int(rc_match.group(1)) if rc_match else 0
        sessions_rc = int(rc_match.group(2)) if rc_match else 0
        body = clean[:rc_match.start()] if rc_match else clean
        if '__COLAB_SESSIONS__' in body:
            usage_text, sessions_text = body.split('__COLAB_SESSIONS__', 1)
        else:
            usage_text, sessions_text = body, ''

        balance_m = re.search(r'Current balance:\s*([0-9]+(?:\.[0-9]+)?)', usage_text)
        rate_m = re.search(r'Usage rate:\s*([0-9]+(?:\.[0-9]+)?)', usage_text)
        count_m = re.search(r'Active assignments:\s*(\d+)', usage_text)
        if usage_rc != 0 or not (balance_m and rate_m and count_m):
            raise ValueError(f'查询 Colab 用量失败：{cls._failure_message(usage_text)}')

        if sessions_rc != 0 and 'no active sessions' not in sessions_text.lower():
            raise ValueError(f'查询 Colab 机器失败：{cls._failure_message(sessions_text)}')

        sessions = []
        pattern = re.compile(
            r'^\[([^\]]+)\]\s+([^\s|]+)\s*\|\s*Hardware:\s*([^|]+?)\s*\|\s*'
            r'Shape:\s*([^|]+?)\s*\|\s*Variant:\s*(.+)$'
        )
        for raw_line in sessions_text.splitlines():
            match = pattern.match(raw_line.strip())
            if not match:
                continue
            name, endpoint, hardware, shape, variant = [part.strip() for part in match.groups()]
            sessions.append({
                'session': name,
                'endpoint': endpoint,
                'hardware': hardware,
                'shape': shape,
                'variant': variant,
                'managed': name != '?',
            })
        return {
            'balance': float(balance_m.group(1)),
            'rate_hourly': float(rate_m.group(1)),
            'assignments_count': int(count_m.group(1)),
            'sessions': sessions,
            'updated_at': time.time(),
        }

    def query_usage(self):
        auth = self.auth_status()
        if not auth.get('logged_in'):
            raise ValueError('尚未登录 Google Colab，请先点击「登录 Google Colab」完成授权。')
        u_rc, u_out, u_timed_out, _ = self._run_command(self._colab_command('usage'), timeout=30)
        if u_timed_out:
            raise ValueError('查询 Colab 计算单元超时。')
        s_rc, s_out, s_timed_out, _ = self._run_command(self._colab_command('sessions'), timeout=30)
        if s_timed_out:
            raise ValueError('查询 Colab 运行中机器超时。')
        combined = f'{u_out}\n__COLAB_SESSIONS__\n{s_out}\n__COLAB_RC__:{u_rc}:{s_rc}\n'
        info = self._parse_usage_and_sessions(combined)
        active_names = {
            item['session']
            for item in info['sessions']
            if item.get('session') and item['session'] != '?'
        }
        with self.lock:
            changed = False
            for stale in [s for s in self.mounted_drives if s not in active_names]:
                self.mounted_drives.pop(stale, None)
                changed = True
            missing = [s for s in active_names if s not in self.mounted_drives]
        detected = {}
        for sess in missing:
            found = self._detect_drive_mount_from_history(sess)
            if found:
                detected[sess] = found
        with self.lock:
            for sess, found in detected.items():
                if sess not in self.mounted_drives:
                    self.mounted_drives[sess] = found
                    changed = True
            if changed:
                self._save_mounted_drives_locked()
            info['mounted_drives'] = copy.deepcopy(self.mounted_drives)
            self.usage_info = copy.deepcopy(info)
        return info

    def session_url(self, session, endpoint=None):
        if not isinstance(session, str) or not session.strip():
            raise ValueError('会话名称无效')
        session = session.strip()
        if session == '?':
            if not isinstance(endpoint, str) or not _VALID_ID_RE.fullmatch(endpoint.strip()):
                raise ValueError('未命名会话需要提供有效的 endpoint')
            ep = endpoint.strip()
            host = 'https://colab.research.google.com'
            url = f'{host}/notebooks/empty.ipynb?dbu=%2Ftun%2Fm%2F{ep}#datalabBackendUrl={host}/tun/m/{ep}'
            return {'session': session, 'url': url}
        if not _VALID_ID_RE.fullmatch(session):
            raise ValueError('会话名称无效')
        auth = self.auth_status()
        if not auth.get('logged_in'):
            raise ValueError('尚未登录 Google Colab，请先点击「登录 Google Colab」完成授权。')
        returncode, output, timed_out, _ = self._run_command(
            self._colab_command('url', '-s', session), timeout=20
        )
        if timed_out:
            raise ValueError('获取 Colab 网页链接超时。')
        clean = self._strip_ansi(output)
        if returncode != 0:
            raise ValueError(f'获取 Colab 网页链接失败：{self._failure_message(clean)}')
        match = re.search(r'https://[^\s]+', clean)
        if not match:
            raise ValueError('未从 Colab CLI 输出中解析到网页链接。')
        url = match.group(0).strip()
        host = urlparse(url).hostname or ''
        if not host.endswith('.google.com'):
            raise ValueError('返回的 Colab 网页链接域名异常。')
        return {'session': session, 'url': url}

    @staticmethod
    def _extract_drive_auth_url(text):
        marker = re.search(r'please\s+visit:\s*(https://[^\s]+)', text, re.IGNORECASE)
        if marker:
            return marker.group(1).strip()
        for match in re.finditer(r'https://[^\s]+', text):
            candidate = match.group(0).strip().rstrip('.')
            host = (urlparse(candidate).hostname or '').lower()
            if 'accounts.google.com' in host or 'oauth' in candidate.lower():
                return candidate
        return None

    def start_drivemount(self, session, mount_path='/content/drive'):
        if not isinstance(session, str) or not _VALID_ID_RE.fullmatch(session.strip()):
            raise ValueError('仅支持为具名 Colab 会话一键挂载 Google Drive')
        session = session.strip()
        if not isinstance(mount_path, str) or not mount_path.strip().startswith('/'):
            raise ValueError('挂载路径无效')
        mount_path = mount_path.strip()
        auth = self.auth_status()
        if not auth.get('logged_in'):
            raise ValueError('尚未登录 Google Colab，请先点击「登录 Google Colab」完成授权。')

        with self.lock:
            if self._drivemount_thread and self._drivemount_thread.is_alive():
                raise ValueError('已有 Google Drive 挂载任务正在进行，请先完成或取消当前任务')
            self._drivemount_cancel.clear()
            self.drivemount_status.update(
                active=True, phase='mounting', session=session, path=mount_path,
                auth_url=None, output='',
                message=f'正在为会话 {session} 挂载 Google Drive 到 {mount_path}…',
            )
            self._drivemount_thread = threading.Thread(
                target=self._drivemount_worker, args=(session, mount_path),
                name=f'colab-drivemount-{session}', daemon=True,
            )
            self._drivemount_thread.start()
            return copy.deepcopy(self.drivemount_status)

    def continue_drivemount(self):
        with self.lock:
            proc = self._drivemount_proc
            phase = self.drivemount_status.get('phase')
            if not proc or proc.poll() is not None or phase != 'awaiting_auth':
                raise ValueError('当前没有等待确认的 Google Drive 授权任务')
            try:
                proc.stdin.write(b'\n')
                proc.stdin.flush()
            except OSError as exc:
                raise ValueError(f'通知挂载进程继续失败：{exc}') from exc
            self.drivemount_status.update(
                phase='authorizing',
                message='已提交确认，正在向云端机器写入 Drive 凭据并完成挂载…',
            )
            return copy.deepcopy(self.drivemount_status)

    def cancel_drivemount(self):
        with self.lock:
            self._drivemount_cancel.set()
            proc = self._drivemount_proc
            thread = self._drivemount_thread
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3)
        with self.lock:
            if self.drivemount_status.get('phase') in {'mounting', 'awaiting_auth', 'authorizing'}:
                self.drivemount_status.update(
                    active=False, phase='cancelled', auth_url=None,
                    message='已取消 Google Drive 挂载。',
                )
            return copy.deepcopy(self.drivemount_status)

    def _drivemount_worker(self, session, mount_path):
        cmd = self._colab_command('drivemount', '-s', session, mount_path)
        env = self._cli_env({
            'PYTHONUNBUFFERED': '1',
            'COLAB_CLI_NO_BROWSER': '1',
        })
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                env=env,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except OSError as exc:
            with self.lock:
                self.drivemount_status.update(
                    active=False, phase='error',
                    message=f'启动 Google Drive 挂载失败：{exc}',
                )
            return

        with self.lock:
            self._drivemount_proc = proc

        decoder = codecs.getincrementaldecoder('utf-8')('replace')
        parts = []

        def read_stream():
            fd = proc.stdout.fileno()
            while True:
                try:
                    raw = os.read(fd, 4096)
                except OSError:
                    break
                if not raw:
                    break
                text = decoder.decode(raw, final=False)
                if not text:
                    continue
                parts.append(text)
                joined = self._strip_ansi(''.join(parts))
                lowered = joined.lower()
                with self.lock:
                    self.drivemount_status['output'] = joined[-1200:].strip()
                    if self.drivemount_status['phase'] == 'mounting':
                        if 'press enter after you have granted access' in lowered:
                            auth_url = self._extract_drive_auth_url(joined)
                            self.drivemount_status.update(
                                phase='awaiting_auth',
                                auth_url=auth_url or self.drivemount_status.get('auth_url'),
                                message='Google 要求在浏览器同意 Drive 访问权限；同意后点击下方「我已同意，继续挂载」。',
                            )
                        elif 'credentials propagated' in lowered:
                            self.drivemount_status.update(
                                phase='authorizing',
                                message='凭据已透传，正在完成 Google Drive 挂载…',
                            )
            tail = decoder.decode(b'', final=True)
            if tail:
                parts.append(tail)

        reader = threading.Thread(target=read_stream, daemon=True)
        reader.start()

        deadline = time.monotonic() + 360
        timed_out = False
        try:
            while proc.poll() is None:
                if self._drivemount_cancel.wait(0.25):
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    break
            if proc.poll() is None:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
        finally:
            reader.join(timeout=2)
            for stream in (proc.stdin, proc.stdout):
                if stream:
                    try:
                        stream.close()
                    except OSError:
                        pass
            with self.lock:
                if self._drivemount_proc is proc:
                    self._drivemount_proc = None

        output = self._strip_ansi(''.join(parts)).strip()
        lowered = output.lower()
        if self._drivemount_cancel.is_set():
            with self.lock:
                self.drivemount_status.update(
                    active=False, phase='cancelled', auth_url=None,
                    output=output[-1200:], message='已取消 Google Drive 挂载。',
                )
            return
        if timed_out:
            with self.lock:
                self.drivemount_status.update(
                    active=False, phase='error', auth_url=None,
                    output=output[-1200:], message='Google Drive 挂载超时，请重试。',
                )
            self.log(f'Colab 会话 {session} 挂载 Google Drive 超时。')
            return
        failed_prop = any(token in lowered for token in (
            'could not be propagated',
            'not found',
            'mount failed',
            'traceback (most recent call last)',
            'valueerror:',
            'credential propagation was unsuccessful',
        ))
        if proc.returncode == 0 and not failed_prop:
            already = 'already mounted' in lowered
            msg = (
                f'Google Drive 已挂载在 {mount_path}（此前已挂载）。'
                if already else f'Google Drive 已成功挂载到 {mount_path}。'
            )
            self._record_mounted_drive(session, mount_path)
            with self.lock:
                self.drivemount_status.update(
                    active=False, phase='success', auth_url=None,
                    output=output[-1200:], message=msg,
                )
            self.log(f'Colab 会话 {session}：{msg}')
        else:
            detail = self._failure_message(output) if output else f'退出码 {proc.returncode}'
            if 'could not be propagated' in lowered:
                detail = 'Drive 凭据未能写入云端机器，请确认浏览器中授权的是与 Colab 登录相同的 Google 账号。'
            with self.lock:
                self.drivemount_status.update(
                    active=False, phase='error', auth_url=None,
                    output=output[-1200:], message=f'挂载 Google Drive 失败：{detail}',
                )
            self.log(f'Colab 会话 {session} 挂载 Google Drive 失败：{detail}')

    def stop_session(self, session, endpoint=None):
        if not isinstance(session, str) or not session.strip():
            raise ValueError('会话名称无效')
        session = session.strip()
        if session != '?' and not _VALID_ID_RE.fullmatch(session):
            raise ValueError('会话名称格式无效')
        if endpoint is not None:
            if not isinstance(endpoint, str) or not _VALID_ID_RE.fullmatch(endpoint.strip()):
                raise ValueError('endpoint 格式无效')
            endpoint = endpoint.strip()
        if session == '?' and not endpoint:
            raise ValueError('未记录名称的会话需要提供 endpoint')

        if session != '?':
            with self.lock:
                entry = self.keepalives.get(session)
                ka_running = bool(entry and entry['thread'] and entry['thread'].is_alive())
            if ka_running:
                self.stop_keepalive(session=session, remote=False)

        if session != '?':
            cmd = self._colab_command('stop', '-s', session)
        else:
            cmd = self._colab_command('--unassign', endpoint)
        returncode, output, timed_out, _ = self._run_command(cmd, timeout=30)
        if timed_out:
            raise ValueError('停止 Colab 机器超时。')
        if returncode != 0:
            raise ValueError(f'停止 Colab 机器失败：{self._failure_message(output)}')
        if session != '?':
            self._remove_mounted_drive(session)
        self.log(f'Colab 会话 {session if session != "?" else endpoint} 已停止释放。')

    def _exec_session(self, session, code, timeout=30):
        cmd = self._colab_command('exec', '-s', session, '--timeout', '15')
        return self._run_command(cmd, timeout=timeout, stdin_text=code)

    def _ensure_remote_keepalive(self, session):
        returncode, output, timed_out, _ = self._exec_session(
            session, _KEEPALIVE_START_CODE, timeout=45
        )
        if timed_out:
            return 'busy', None
        clean = self._strip_ansi(output)
        if returncode != 0:
            lowered = clean.lower()
            if 'not found' in lowered or 'lost' in lowered:
                return 'gone', None
            if 'timed out' in lowered or 'timeout' in lowered:
                return 'busy', None
            raise ValueError(self._failure_message(clean))
        pid_match = re.search(r'keepalive\s+(?:started|running)\s+pid=(\d+)', clean)
        pid = int(pid_match.group(1)) if pid_match else None
        return 'ok', pid

    def _session_kernel_state(self, session):
        cmd = self._colab_command('status', '-s', session)
        returncode, output, timed_out, _ = self._run_command(cmd, timeout=20)
        if timed_out:
            return 'unknown'
        clean = self._strip_ansi(output).lower()
        if 'not found' in clean:
            return 'gone'
        if returncode != 0:
            return 'unknown'
        if 'status: busy' in clean:
            return 'busy'
        if 'status: idle' in clean:
            return 'idle'
        return 'unknown'

    def start_keepalive(self, session, gpu_model=None):
        if not isinstance(session, str) or not _VALID_ID_RE.fullmatch(session.strip()):
            raise ValueError('无效的 Colab 会话名称，无法开启保活')
        session = session.strip()
        with self.lock:
            existing = self.keepalives.get(session)
            if existing and existing['thread'] and existing['thread'].is_alive():
                return
            stop_event = threading.Event()
            status = {
                'active': True, 'phase': 'starting', 'session': session,
                'gpu_model': gpu_model, 'remote_pid': None, 'last_ping_at': None,
                'busy': False, 'message': f'正在为会话 {session} 启动后台 while 1 保活…',
            }
            entry = {'stop': stop_event, 'thread': None, 'status': status}
            thread = threading.Thread(
                target=self._keepalive_loop, args=(session, stop_event, entry),
                name=f'colab-keepalive-{session}', daemon=True,
            )
            entry['thread'] = thread
            self.keepalives[session] = entry
            self._last_keepalive_session = session
            thread.start()

    def stop_keepalive(self, session=None, remote=True):
        if session is not None:
            if not isinstance(session, str) or not session.strip():
                raise ValueError('无效的 Colab 会话名称')
            targets = [session.strip()]
        else:
            with self.lock:
                targets = list(self.keepalives.keys())

        stopped_entries = []
        with self.lock:
            for sess in targets:
                entry = self.keepalives.get(sess)
                if not entry:
                    continue
                was_running = bool(entry['thread'] and entry['thread'].is_alive())
                was_busy = bool(entry['status'].get('busy'))
                entry['stop'].set()
                stopped_entries.append((sess, entry, was_running, was_busy))

        current = threading.current_thread()
        for sess, entry, was_running, was_busy in stopped_entries:
            thread = entry['thread']
            if thread and thread.is_alive() and thread is not current:
                thread.join(timeout=3)
            if remote and was_running and not was_busy:
                try:
                    self._exec_session(sess, _KEEPALIVE_STOP_CODE, timeout=20)
                except Exception:
                    pass
            with self.lock:
                entry['status'].update(
                    active=False, phase='stopped', remote_pid=None, busy=False,
                    message='后台保活已停止。',
                )
                self._last_keepalive_status = copy.deepcopy(entry['status'])
                if self.keepalives.get(sess) is entry:
                    self.keepalives.pop(sess, None)
            if was_running:
                self.log(f'Colab 会话 {sess} 后台保活已停止。')

        if not stopped_entries and session is None:
            with self.lock:
                self._last_keepalive_status.update(
                    active=False, phase='stopped', remote_pid=None, busy=False,
                    message='后台保活已停止。',
                )

    def _finish_keepalive_state(self, session, entry, phase, message):
        with self.lock:
            entry['status'].update(
                active=False, phase=phase, remote_pid=None, busy=False, message=message,
            )
            self._last_keepalive_status = copy.deepcopy(entry['status'])
            if self.keepalives.get(session) is entry:
                self.keepalives.pop(session, None)

    def _keepalive_loop(self, session, stop_event, entry):
        retry_delay = min(5.0, max(0.05, self.keepalive_interval))
        announced_pid = None
        announced_busy = False
        failures = 0
        first_cycle = True

        while not stop_event.is_set():
            if not first_cycle:
                wait_seconds = retry_delay if failures > 0 and announced_pid is None and not announced_busy else self.keepalive_interval
                if stop_event.wait(wait_seconds):
                    return
            first_cycle = False

            try:
                kstate = self._session_kernel_state(session)
                if kstate == 'gone':
                    self._remove_mounted_drive(session)
                    msg = '会话已失效或已释放，保活自动停止。'
                    self._finish_keepalive_state(session, entry, 'stopped', msg)
                    self.log(f'Colab 会话 {session} 已停止，后台保活结束。')
                    return
                if kstate == 'busy':
                    failures = 0
                    with self.lock:
                        entry['status'].update(
                            active=True, phase='running', busy=True,
                            last_ping_at=time.time(),
                            message='内核忙碌中（用户任务运行中），任务结束后将自动恢复后台保活。',
                        )
                    if not announced_busy:
                        announced_busy = True
                        self.log(f'Colab 会话 {session} 内核忙碌中（任务运行中），将在任务结束后自动恢复保活。')
                    continue

                state, pid = self._ensure_remote_keepalive(session)
                if state == 'gone':
                    self._remove_mounted_drive(session)
                    msg = '会话已失效或已释放，保活自动停止。'
                    self._finish_keepalive_state(session, entry, 'stopped', msg)
                    self.log(f'Colab 会话 {session} 已停止，后台保活结束。')
                    return
                if state == 'busy':
                    failures = 0
                    with self.lock:
                        entry['status'].update(
                            active=True, phase='running', busy=True,
                            last_ping_at=time.time(),
                            message='内核忙碌中（用户任务运行中），任务结束后将自动恢复后台保活。',
                        )
                    if not announced_busy:
                        announced_busy = True
                        self.log(f'Colab 会话 {session} 内核忙碌中（任务运行中），将在任务结束后自动恢复保活。')
                    continue

                failures = 0
                was_busy = announced_busy
                announced_busy = False
                with self.lock:
                    entry['status'].update(
                        active=True, phase='running', busy=False, remote_pid=pid,
                        last_ping_at=time.time(),
                        message=f'后台 while 1 保活运行中（每 {int(self.keepalive_interval)} 秒心跳，不阻塞内核）。',
                    )
                if announced_pid != pid or was_busy:
                    announced_pid = pid
                    if was_busy:
                        self.log(f'Colab 会话 {session} 任务结束，已自动恢复后台 while 1 保活（PID {pid or "?"}）。')
                    else:
                        self.log(f'Colab 会话 {session} 已开启后台 while 1 保活（PID {pid or "?"}）。')
            except Exception as exc:
                if stop_event.is_set():
                    return
                err_text = str(exc)
                if '登录状态异常' in err_text:
                    self._finish_keepalive_state(session, entry, 'error', f'后台保活已停止：{err_text}')
                    self.log(f'Colab 会话 {session} 保活停止：{err_text}')
                    return
                failures += 1
                with self.lock:
                    entry['status'].update(
                        active=True, phase='running',
                        message=f'保活心跳临时异常（第 {failures} 次，将继续重试）：{err_text}',
                    )

    def _run(self, models, keep_alive=False):
        try:
            self._preflight()
            while not self.stop_event.is_set():
                for model in models:
                    if self.stop_event.is_set():
                        return
                    with self.lock:
                        self.status['attempts'] += 1
                    self.phase('new')
                    self.log(f'尝试申请 Colab {model}；CLI 内部重试已设为 0。')
                    self._last_skip_reason = None
                    result, output = self._allocate(model)
                    if result is None:
                        return
                    if result is False:
                        if not self._last_skip_reason:
                            self.log(f'Colab {model} 当前不可分配，跳过并继续下一型号。')
                        continue
                    with self.lock:
                        self.status['result'] = {
                            'source': 'colab', 'gpu_model': model, 'session': result}
                    self.phase('success')
                    self.log(f'Colab {model} 已申请成功，会话 {result}；任务已停止。')
                    should_keepalive = (
                        self.auto_keepalive if keep_alive == 'auto' else bool(keep_alive)
                    )
                    if should_keepalive:
                        self.start_keepalive(result, gpu_model=model)
                    return
                if not self.stop_event.is_set():
                    self.phase('waiting')
                    self.log(f'本轮型号均不可分配，{RETRY_SECONDS} 秒后按配置顺序重试。')
                    self.stop_event.wait(RETRY_SECONDS)
        except Exception as exc:
            self.phase('error')
            self.log(str(exc))
        finally:
            if self.stop_event.is_set() and self.snapshot()['phase'] not in {'success', 'error'}:
                self.phase('stopped')
