"""Pure Win32 system tray host for AutoDL + Colab GPU Monitor (no extra deps)."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys
import threading
import webbrowser


APP_MUTEX_NAME = 'Local\\AutoDLGPUMonitorV1'
WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20

WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
IDI_APPLICATION = 32512

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002

MB_OK = 0x00000000
MB_ICONINFORMATION = 0x00000040
MB_ICONERROR = 0x00000010

ID_OPEN_WEB = 1001
ID_OPEN_DIR = 1002
ID_RESTART = 1003
ID_EXIT = 1004


LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t


def _bundle_base():
    if getattr(sys, 'frozen', False):
        meipass = getattr(sys, '_MEIPASS', None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def find_icon_path():
    candidates = [
        _bundle_base() / 'assets' / 'app.ico',
        Path(sys.executable).resolve().parent / 'assets' / 'app.ico',
        Path(__file__).resolve().parent / 'assets' / 'app.ico',
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def show_message_box(title, text, error=False):
    if sys.platform != 'win32':
        print(f'[{title}] {text}', flush=True)
        return
    user32 = ctypes.windll.user32
    user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    user32.MessageBoxW.restype = ctypes.c_int
    flags = MB_OK | (MB_ICONERROR if error else MB_ICONINFORMATION)
    user32.MessageBoxW(None, str(text), str(title), flags)


def create_app_mutex(name=APP_MUTEX_NAME):
    if sys.platform != 'win32':
        return None
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    return kernel32.CreateMutexW(None, False, name)


def close_handle(handle):
    if sys.platform != 'win32' or not handle:
        return
    kernel32 = ctypes.windll.kernel32
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle(handle)


if sys.platform == 'win32':
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ('style', wintypes.UINT),
            ('lpfnWndProc', WNDPROC),
            ('cbClsExtra', ctypes.c_int),
            ('cbWndExtra', ctypes.c_int),
            ('hInstance', wintypes.HINSTANCE),
            ('hIcon', wintypes.HICON),
            ('hCursor', wintypes.HANDLE),
            ('hbrBackground', wintypes.HANDLE),
            ('lpszMenuName', wintypes.LPCWSTR),
            ('lpszClassName', wintypes.LPCWSTR),
        ]

    class GUID(ctypes.Structure):
        _fields_ = [
            ('Data1', wintypes.DWORD),
            ('Data2', wintypes.WORD),
            ('Data3', wintypes.WORD),
            ('Data4', ctypes.c_ubyte * 8),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ('cbSize', wintypes.DWORD),
            ('hWnd', wintypes.HWND),
            ('uID', wintypes.UINT),
            ('uFlags', wintypes.UINT),
            ('uCallbackMessage', wintypes.UINT),
            ('hIcon', wintypes.HICON),
            ('szTip', wintypes.WCHAR * 128),
            ('dwState', wintypes.DWORD),
            ('dwStateMask', wintypes.DWORD),
            ('szInfo', wintypes.WCHAR * 256),
            ('uTimeoutOrVersion', wintypes.UINT),
            ('szInfoTitle', wintypes.WCHAR * 64),
            ('dwInfoFlags', wintypes.DWORD),
            ('guidItem', GUID),
            ('hBalloonIcon', wintypes.HICON),
        ]


class SystemTrayHost:
    """Runs the local HTTP console in the background with a native Win32 tray icon."""

    def __init__(self, url, data_dir, start_service_fn, stop_service_fn,
                 icon_path=None, open_browser=True):
        self.url = url
        self.data_dir = Path(data_dir)
        self.start_service_fn = start_service_fn
        self.stop_service_fn = stop_service_fn
        self.icon_path = Path(icon_path) if icon_path else find_icon_path()
        self.open_browser = open_browser

        self.hwnd = None
        self.hicon = None
        self.hinst = None
        self.taskbar_created_msg = 0
        self._wndproc = None
        self._lock = threading.Lock()
        self._service = None
        self._restarting = False
        self._stopping = False

    def _bind_win32(self):
        self.user32 = ctypes.windll.user32
        self.shell32 = ctypes.windll.shell32
        self.kernel32 = ctypes.windll.kernel32

        u = self.user32
        u.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
        u.RegisterClassW.restype = wintypes.ATOM
        u.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        u.RegisterWindowMessageW.restype = wintypes.UINT
        u.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
        ]
        u.CreateWindowExW.restype = wintypes.HWND
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
        u.DefWindowProcW.restype = LRESULT
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.DestroyWindow.restype = wintypes.BOOL
        u.PostQuitMessage.argtypes = [ctypes.c_int]
        u.PostQuitMessage.restype = None
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
        u.PostMessageW.restype = wintypes.BOOL
        u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        u.GetMessageW.restype = ctypes.c_int
        u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.TranslateMessage.restype = wintypes.BOOL
        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.restype = LRESULT
        u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.LoadImageW.restype = wintypes.HANDLE
        u.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
        u.LoadIconW.restype = wintypes.HICON
        u.DestroyIcon.argtypes = [wintypes.HICON]
        u.DestroyIcon.restype = wintypes.BOOL
        u.CreatePopupMenu.argtypes = []
        u.CreatePopupMenu.restype = wintypes.HMENU
        u.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        u.AppendMenuW.restype = wintypes.BOOL
        u.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
        u.SetMenuDefaultItem.restype = wintypes.BOOL
        u.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
        u.TrackPopupMenu.restype = wintypes.BOOL
        u.DestroyMenu.argtypes = [wintypes.HMENU]
        u.DestroyMenu.restype = wintypes.BOOL
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.SetForegroundWindow.restype = wintypes.BOOL
        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.GetCursorPos.restype = wintypes.BOOL

        self.shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        self.shell32.Shell_NotifyIconW.restype = wintypes.BOOL

        self.kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        self.kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    def _load_icon(self):
        if self.icon_path and self.icon_path.is_file():
            handle = self.user32.LoadImageW(
                None, str(self.icon_path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE
            )
            if handle:
                return handle
        return self.user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))

    def _add_tray_icon(self, balloon=False):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self.hicon
        nid.szTip = f'AutoDL + Colab 抢卡控制台 ({self.url})'[:127]
        if balloon:
            nid.uFlags |= NIF_INFO
            nid.szInfoTitle = 'AutoDL + Colab 抢卡控制台'
            nid.szInfo = '已在系统托盘运行。左键点击图标可随时打开网页，右键可重启或退出。'
            nid.dwInfoFlags = NIIF_INFO
        self.shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    def _remove_tray_icon(self):
        if not self.hwnd:
            return
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        self.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

    def _show_context_menu(self):
        menu = self.user32.CreatePopupMenu()
        try:
            self.user32.AppendMenuW(menu, MF_STRING, ID_OPEN_WEB, '打开控制台网页')
            self.user32.AppendMenuW(menu, MF_STRING, ID_OPEN_DIR, '打开数据与日志目录')
            self.user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            self.user32.AppendMenuW(menu, MF_STRING, ID_RESTART, '重启本地服务')
            self.user32.AppendMenuW(menu, MF_STRING, ID_EXIT, '退出')
            self.user32.SetMenuDefaultItem(menu, ID_OPEN_WEB, 0)
            pt = wintypes.POINT()
            self.user32.GetCursorPos(ctypes.byref(pt))
            self.user32.SetForegroundWindow(self.hwnd)
            self.user32.TrackPopupMenu(
                menu, TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON,
                pt.x, pt.y, 0, self.hwnd, None,
            )
            self.user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        finally:
            self.user32.DestroyMenu(menu)

    def _open_data_dir(self):
        target = self.data_dir / '.local'
        if not target.exists():
            target = self.data_dir
        try:
            os.startfile(str(target))
        except OSError:
            pass

    def _restart_service(self):
        with self._lock:
            if self._restarting or self._stopping:
                return
            self._restarting = True
            current = self._service
            self._service = None

        def worker():
            try:
                if current is not None:
                    self.stop_service_fn(current)
                new_service = self.start_service_fn(on_external_shutdown=self.request_exit)
                with self._lock:
                    if self._stopping:
                        self.stop_service_fn(new_service)
                        return
                    self._service = new_service
                webbrowser.open(self.url)
            except Exception as exc:
                show_message_box('重启服务失败', f'无法重启本地控制台服务：\n{exc}', error=True)
                self.request_exit()
            finally:
                with self._lock:
                    self._restarting = False

        threading.Thread(target=worker, name='tray-restart', daemon=True).start()

    def request_exit(self):
        hwnd = self.hwnd
        if hwnd and sys.platform == 'win32':
            try:
                self.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass

    def _shutdown_service(self):
        with self._lock:
            self._stopping = True
            current = self._service
            self._service = None
        if current is not None:
            try:
                self.stop_service_fn(current)
            except Exception:
                pass

    def _handle_message(self, hwnd, msg, wparam, lparam):
        if msg == self.taskbar_created_msg and self.taskbar_created_msg:
            self._add_tray_icon(balloon=False)
            return 0
        if msg == WM_TRAYICON:
            event = lparam & 0xFFFF
            if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                webbrowser.open(self.url)
                return 0
            if event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._show_context_menu()
                return 0
            return 0
        if msg == WM_COMMAND:
            cmd = wparam & 0xFFFF
            if cmd == ID_OPEN_WEB:
                webbrowser.open(self.url)
            elif cmd == ID_OPEN_DIR:
                self._open_data_dir()
            elif cmd == ID_RESTART:
                self._restart_service()
            elif cmd == ID_EXIT:
                self.user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_QUERYENDSESSION:
            return 1
        if msg in (WM_CLOSE, WM_ENDSESSION):
            self.user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            self._remove_tray_icon()
            self._shutdown_service()
            self.user32.PostQuitMessage(0)
            return 0
        return self.user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self):
        if sys.platform != 'win32':
            raise RuntimeError('SystemTrayHost only runs on Windows')
        self._bind_win32()
        self._service = self.start_service_fn(on_external_shutdown=self.request_exit)

        self.hinst = self.kernel32.GetModuleHandleW(None)
        self.hicon = self._load_icon()
        self.taskbar_created_msg = self.user32.RegisterWindowMessageW('TaskbarCreated')
        class_name = f'AutoDLMonitorTray_{os.getpid()}'
        self._wndproc = WNDPROC(self._handle_message)

        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = self.hinst
        wc.hIcon = self.hicon
        wc.lpszClassName = class_name
        self.user32.RegisterClassW(ctypes.byref(wc))

        self.hwnd = self.user32.CreateWindowExW(
            0, class_name, 'AutoDL + Colab GPU Monitor', 0,
            0, 0, 0, 0, None, None, self.hinst, None,
        )
        if not self.hwnd:
            self._shutdown_service()
            raise RuntimeError('创建系统托盘窗口失败')

        self._add_tray_icon(balloon=True)
        if self.open_browser:
            webbrowser.open(self.url)

        msg = wintypes.MSG()
        try:
            while self.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                self.user32.TranslateMessage(ctypes.byref(msg))
                self.user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            self._remove_tray_icon()
            self._shutdown_service()
            if self.hicon and self.icon_path and self.icon_path.is_file():
                try:
                    self.user32.DestroyIcon(self.hicon)
                except Exception:
                    pass
