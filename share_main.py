"""Launch one local service in system tray (packaged GUI) or console mode."""
import json
import sys
import time
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener
import webbrowser

ROOT = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent
PORT = 18765
URL = f'http://127.0.0.1:{PORT}'


def _parse_port(args):
    for idx, arg in enumerate(args):
        if arg == '--port' and idx + 1 < len(args):
            try:
                value = int(args[idx + 1])
                if 1 <= value <= 65535:
                    return value
            except ValueError:
                pass
        elif arg.startswith('--port='):
            try:
                value = int(arg.split('=', 1)[1])
                if 1 <= value <= 65535:
                    return value
            except ValueError:
                pass
    return PORT


def inspect(port=None):
    url = f'http://127.0.0.1:{port}' if port else URL
    try:
        opener = build_opener(ProxyHandler({}))
        with opener.open(url + '/api/status', timeout=2) as response:
            data = json.load(response)
        root = data.get('app_root')
        return (data.get('app_id') == 'autodl-share-v1' and isinstance(root, str)
                and bool(root.strip()) and Path(root).resolve() == ROOT)
    except (OSError, ValueError, TypeError, KeyError):
        return False


def request_shutdown(port=None):
    """Ask the already-running local service from this folder to shut down cleanly."""
    url = f'http://127.0.0.1:{port}' if port else URL
    try:
        opener = build_opener(ProxyHandler({}))
        req = Request(url + '/api/shutdown', data=b'{}',
                      headers={'Content-Type': 'application/json'}, method='POST')
        with opener.open(req, timeout=3) as response:
            if response.status != 200:
                return False
    except Exception:
        return False
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        if not inspect(port=port):
            return True
        time.sleep(0.2)
    return not inspect(port=port)


def choose_duplicate_action():
    """Prompt user when the service is already running. Non-interactive defaults to '1'."""
    if not sys.stdin or not sys.stdin.isatty():
        return '1'
    print('=' * 60, flush=True)
    print(f'  [提示] 检测到抢卡控制台已在运行中！({URL})', flush=True)
    print('=' * 60, flush=True)
    print('  请选择操作（输入数字后按回车）：', flush=True)
    print('    1. 直接打开网页控制台（保持原服务继续运行）', flush=True)
    print('    2. 重启服务并打开网页（关闭旧服务后重新启动）', flush=True)
    print('    3. 关闭正在运行的后台服务并退出', flush=True)
    print('    0. 取消并退出', flush=True)
    print('=' * 60, flush=True)
    while True:
        try:
            choice = input('  请输入选项 [1/2/3/0] (默认 1): ').strip()
        except EOFError:
            return '1'
        if choice == '':
            return '1'
        if choice in {'0', '1', '2', '3'}:
            return choice
        print('  输入无效，请输入 1、2、3 或 0。', flush=True)


def _is_port_in_use(exc):
    return getattr(exc, 'winerror', None) in (10048, 10013) or exc.errno in (48, 98)


def _run_tray(platform=None, open_browser=True, port=PORT):
    from tray_app import SystemTrayHost, close_handle, create_app_mutex, show_message_box
    from ui import start_background_service, stop_background_service

    url = f'http://127.0.0.1:{port}'
    if inspect(port=port):
        if open_browser:
            webbrowser.open(url)
        return

    mutex = create_app_mutex()
    try:
        def start_fn(on_external_shutdown=None):
            return start_background_service(
                port=port, platform=platform, on_external_shutdown=on_external_shutdown
            )

        host = SystemTrayHost(
            url=url,
            data_dir=ROOT,
            start_service_fn=start_fn,
            stop_service_fn=stop_background_service,
            open_browser=open_browser,
        )
        try:
            host.run()
        except OSError as exc:
            if not _is_port_in_use(exc):
                show_message_box('启动失败', f'无法启动本地控制台服务：\n{exc}', error=True)
                raise SystemExit(1)
            if inspect(port=port):
                if open_browser:
                    webbrowser.open(url)
                return
            show_message_box(
                '端口已被占用',
                f'端口 {port} 已被其他程序或另一个副本占用。\n请先关闭旧程序后重试。',
                error=True,
            )
            raise SystemExit(1)
    finally:
        close_handle(mutex)


def main():
    requested_args = sys.argv[1:]
    if '--colab-cli' in requested_args:
        idx = requested_args.index('--colab-cli')
        from colab_cli_entry import main as cli_main
        raise SystemExit(cli_main(requested_args[idx + 1:]))

    port = _parse_port(requested_args)
    url = f'http://127.0.0.1:{port}'
    use_tray = (
        sys.platform == 'win32'
        and '--console' not in requested_args
        and ('--tray' in requested_args or getattr(sys, 'frozen', False))
    )
    platform = 'colab' if '--colab' in requested_args else ('autodl' if '--autodl' in requested_args else None)
    open_browser = '--no-browser' not in requested_args

    if use_tray:
        _run_tray(platform=platform, open_browser=open_browser, port=port)
        return

    from ui import main as serve
    from tray_app import close_handle, create_app_mutex

    mutex = create_app_mutex()
    platform_args = [arg for arg in requested_args if arg in {'--autodl', '--colab'}]
    sys.argv = [sys.argv[0], '--port', str(port)]
    if platform_args:
        sys.argv.extend(platform_args[:1])
    if not open_browser:
        sys.argv.append('--no-browser')
    try:
        try:
            serve()
        except OSError as exc:
            if not _is_port_in_use(exc):
                raise
            if inspect() if port == PORT else inspect(port=port):
                choice = choose_duplicate_action()
                if choice == '1':
                    print(f'  [OK] 正在为您打开已有控制台网页：{url}', flush=True)
                    print('  提示：请保持最初打开的控制台窗口不要关闭。', flush=True)
                    webbrowser.open(url)
                    return
                if choice == '2':
                    print('  -> 正在关闭旧服务以重启...', flush=True)
                    if not (request_shutdown() if port == PORT else request_shutdown(port=port)):
                        print('  [失败] 旧服务未响应关闭请求（可能是旧版本），请手动关闭旧控制台窗口后重试。', flush=True)
                        raise SystemExit(1)
                    print('  [OK] 旧服务已关闭，正在重新启动控制台...', flush=True)
                    serve()
                    return
                if choice == '3':
                    print('  -> 正在关闭后台运行的控制台服务...', flush=True)
                    if not (request_shutdown() if port == PORT else request_shutdown(port=port)):
                        print('  [失败] 旧服务未响应关闭请求（可能是旧版本），请手动关闭旧控制台窗口。', flush=True)
                        raise SystemExit(1)
                    print('  [OK] 控制台服务已安全关闭。', flush=True)
                    return
                print('  已取消操作。', flush=True)
                return
            print('=' * 60, flush=True)
            print(f'  [启动失败] 端口 {port} 已被其他程序或另一个副本占用。', flush=True)
            print('  请先关闭占用该端口的旧窗口，然后再重新双击 启动控制台.bat。', flush=True)
            print('=' * 60, flush=True)
            raise SystemExit(1)
    finally:
        close_handle(mutex)


if __name__ == '__main__':
    main()
