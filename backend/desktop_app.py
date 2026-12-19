"""Path of Assistant — Native Windows Desktop Window (WebView2 via pywebview).

Replaces launching a full Chrome/Edge `--app` profile with a lightweight
standalone WebView2 window using the `pywebview` dependency already bundled
for the in-game overlay:
- Lower memory footprint (no full browser profile or extensions loaded)
- Zero browser chrome (no address bar or tabs)
- Default right-click context menu & browser shortcuts (Ctrl+F, F5) enabled
  without enabling DevTools
- External links open in the user's default system browser
- Dark Windows title bar, custom title-bar & taskbar icon (via explicit
  AppUserModelID + WM_SETICON), persistent localStorage, and named-mutex
  single-instance window focus
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

APP_TITLE = "Path of Assistant"
APP_URL = "http://127.0.0.1:8765"
APP_USER_MODEL_ID = "PathOfAssistant.DesktopApp"
MUTEX_NAME = "Local\\PathOfAssistant.DesktopWindow"

BACKEND_DIR = Path(__file__).resolve().parent
REPO_ROOT = BACKEND_DIR.parent
LOG_PATH = BACKEND_DIR / "data" / "desktop_app.log"
PID_PATH = BACKEND_DIR / "data" / "desktop_app.pid"
STORAGE_DIR = BACKEND_DIR / "data" / "webview_profile"
ICON_PATH = REPO_ROOT / "assets" / "poe2-oracle.ico"

IS_WINDOWS = sys.platform == "win32"

# Win32 constants
ERROR_ALREADY_EXISTS = 183
SW_RESTORE = 9
WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
DWMWA_USE_IMMERSIVE_DARK_MODE_ATTRS = (20, 19)

logger = logging.getLogger("poe2.desktop")

# Win32 API bindings (configured lazily with explicit argtypes/restype on Windows)
_win32_ready = False
_user32: Any = None
_kernel32: Any = None
_dwmapi: Any = None
_shell32: Any = None
_WNDENUMPROC: Any = None


def _configure_logging() -> None:
    """Set up file + stderr logging. Called from main() only for the primary instance."""
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(str(LOG_PATH), encoding="utf-8", mode="w"))
    except Exception:
        pass
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [desktop] %(levelname)s: %(message)s",
        handlers=handlers,
    )


def _init_win32() -> bool:
    """Configure Win32 DLL bindings with explicit argtypes/restype."""
    global _win32_ready, _user32, _kernel32, _dwmapi, _shell32, _WNDENUMPROC
    if not IS_WINDOWS:
        return False
    if _win32_ready:
        return True

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    _WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    _kernel32.CreateMutexW.restype = wt.HANDLE
    _kernel32.CloseHandle.argtypes = [wt.HANDLE]
    _kernel32.CloseHandle.restype = wt.BOOL

    _user32.IsWindow.argtypes = [wt.HWND]
    _user32.IsWindow.restype = wt.BOOL
    _user32.IsIconic.argtypes = [wt.HWND]
    _user32.IsIconic.restype = wt.BOOL
    _user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wt.BOOL
    _user32.SetForegroundWindow.argtypes = [wt.HWND]
    _user32.SetForegroundWindow.restype = wt.BOOL
    _user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wt.DWORD
    _user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.EnumWindows.argtypes = [_WNDENUMPROC, wt.LPARAM]
    _user32.EnumWindows.restype = wt.BOOL
    _user32.LoadImageW.argtypes = [
        wt.HINSTANCE,
        wt.LPCWSTR,
        wt.UINT,
        ctypes.c_int,
        ctypes.c_int,
        wt.UINT,
    ]
    _user32.LoadImageW.restype = wt.HANDLE
    _user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    _user32.SendMessageW.restype = ctypes.c_ssize_t
    _user32.DestroyIcon.argtypes = [wt.HICON]
    _user32.DestroyIcon.restype = wt.BOOL

    _dwmapi.DwmSetWindowAttribute.argtypes = [
        wt.HWND,
        wt.DWORD,
        ctypes.c_void_p,
        wt.DWORD,
    ]
    _dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long

    _shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [wt.LPCWSTR]
    _shell32.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long

    _win32_ready = True
    return True


def _set_app_user_model_id() -> None:
    """Detach taskbar identity from pythonw.exe so Windows shows the app's own icon."""
    if not _init_win32():
        return
    try:
        _shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        logger.debug("Failed to set AppUserModelID", exc_info=True)


def acquire_single_instance_mutex(mutex_name: str = MUTEX_NAME) -> tuple[int | None, bool]:
    """Acquire a named mutex for single-instance detection.

    Returns ``(handle, already_running)``. If another instance owns the mutex,
    closes the duplicate handle and returns ``(None, True)``.
    """
    if not _init_win32():
        return None, False
    handle = _kernel32.CreateMutexW(None, False, mutex_name)
    last_error = ctypes.get_last_error()
    if not handle:
        logger.warning("CreateMutexW failed with Win32 error %s", last_error)
        return None, False
    if last_error == ERROR_ALREADY_EXISTS:
        _kernel32.CloseHandle(handle)
        return None, True
    return int(handle), False


def release_single_instance_mutex(handle: int | None) -> None:
    if handle and _init_win32():
        try:
            _kernel32.CloseHandle(wt.HANDLE(handle))
        except Exception:
            pass


def write_instance_state(pid: int, hwnd: int | None = None, path: Path = PID_PATH) -> None:
    """Persist the running instance's PID (and window handle once shown)."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"pid": int(pid), "hwnd": int(hwnd) if hwnd else 0}
        path.write_text(json.dumps(payload), encoding="utf-8")
    except Exception:
        logger.debug("Failed to write instance state file", exc_info=True)


def read_instance_state(path: Path = PID_PATH) -> tuple[int, int]:
    """Return ``(pid, hwnd)`` from the instance state file, or ``(0, 0)`` if unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return int(data.get("pid") or 0), int(data.get("hwnd") or 0)
    except Exception:
        return 0, 0


def remove_instance_state(expected_pid: int, path: Path = PID_PATH) -> None:
    """Remove the instance state file only if it still belongs to ``expected_pid``."""
    pid, _ = read_instance_state(path)
    if pid == expected_pid:
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass


def _window_pid(hwnd: int) -> int:
    pid = wt.DWORD(0)
    _user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
    return int(pid.value)


def _window_title(hwnd: int) -> str:
    length = _user32.GetWindowTextLengthW(wt.HWND(hwnd))
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    _user32.GetWindowTextW(wt.HWND(hwnd), buf, length + 1)
    return buf.value


def find_instance_hwnd(
    expected_pid: int,
    recorded_hwnd: int = 0,
    title: str = APP_TITLE,
) -> int:
    """Locate the existing Path of Assistant window owned by ``expected_pid``.

    Never matches an unrelated process that happens to share the same window title.
    """
    if expected_pid <= 0 or not _init_win32():
        return 0

    if recorded_hwnd and _user32.IsWindow(wt.HWND(recorded_hwnd)):
        if _window_pid(recorded_hwnd) == expected_pid:
            return int(recorded_hwnd)

    found = 0

    def _callback(hwnd: int, _lparam: int) -> bool:
        nonlocal found
        if _window_pid(hwnd) == expected_pid and _window_title(hwnd) == title:
            found = int(hwnd)
            return False  # stop enumeration
        return True

    _user32.EnumWindows(_WNDENUMPROC(_callback), 0)
    return found


def focus_window(hwnd: int) -> bool:
    """Bring ``hwnd`` to the foreground, restoring it only if minimized (never un-maximizing)."""
    if not hwnd or not _init_win32():
        return False
    handle = wt.HWND(hwnd)
    if not _user32.IsWindow(handle):
        return False
    if _user32.IsIconic(handle):
        _user32.ShowWindow(handle, SW_RESTORE)
    _user32.SetForegroundWindow(handle)
    return True


def focus_existing_instance(path: Path = PID_PATH) -> bool:
    """Focus the already-running instance's window, verified by owning PID."""
    pid, recorded_hwnd = read_instance_state(path)
    hwnd = find_instance_hwnd(pid, recorded_hwnd)
    if not hwnd:
        return False
    return focus_window(hwnd)


def _get_window_hwnd(window: Any) -> int:
    """Extract the native Win32 HWND from a pywebview Window."""
    native = getattr(window, "native", None)
    if native is not None:
        handle = getattr(native, "Handle", None)
        if handle is not None:
            try:
                return int(handle.ToInt64())
            except Exception:
                try:
                    return int(handle.ToInt32())
                except Exception:
                    pass
    return find_instance_hwnd(os.getpid())


def _enable_dark_title_bar(hwnd: int) -> None:
    if not hwnd or not _init_win32():
        return
    try:
        value = ctypes.c_int(1)
        for attr in DWMWA_USE_IMMERSIVE_DARK_MODE_ATTRS:
            _dwmapi.DwmSetWindowAttribute(
                wt.HWND(hwnd),
                wt.DWORD(attr),
                ctypes.byref(value),
                wt.DWORD(ctypes.sizeof(value)),
            )
    except Exception:
        logger.debug("Failed to enable dark title bar", exc_info=True)


def _apply_window_icons(hwnd: int, icon_path: Path) -> list[int]:
    """Apply crisp small (title bar) and big (taskbar / Alt+Tab) Win32 icons.

    Returns created HICON handles so the caller can keep them alive until exit.
    """
    handles: list[int] = []
    if not hwnd or not icon_path.is_file() or not _init_win32():
        return handles
    try:
        icon_str = str(icon_path)
        small = _user32.LoadImageW(None, icon_str, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        if small:
            _user32.SendMessageW(wt.HWND(hwnd), WM_SETICON, ICON_SMALL, int(small))
            handles.append(int(small))
        big = _user32.LoadImageW(
            None, icon_str, IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE
        )
        if big:
            _user32.SendMessageW(wt.HWND(hwnd), WM_SETICON, ICON_BIG, int(big))
            handles.append(int(big))
    except Exception:
        logger.debug("Failed to apply Win32 window icons", exc_info=True)
    return handles


def _destroy_icons(handles: list[int]) -> None:
    if not handles or not _init_win32():
        return
    for handle in handles:
        try:
            _user32.DestroyIcon(wt.HICON(handle))
        except Exception:
            pass
    handles.clear()


def apply_webview2_settings(core_webview2: Any) -> bool:
    """Re-enable default context menu and browser shortcuts (Ctrl+F, F5) without DevTools."""
    if core_webview2 is None:
        return False
    settings = getattr(core_webview2, "Settings", None)
    if settings is None:
        return False
    settings.AreDefaultContextMenusEnabled = True
    settings.AreBrowserAcceleratorKeysEnabled = True
    settings.AreDevToolsEnabled = False
    return True


def _configure_webview2_on_ui_thread(window: Any, hooked_state: dict[str, bool]) -> None:
    """Ensure WebView2 enables context menus & accelerator keys (even on slow-start error pages)."""
    native = getattr(window, "native", None)
    if native is None:
        return

    def _apply() -> None:
        wv = getattr(native, "webview", None)
        if wv is None:
            return
        if apply_webview2_settings(getattr(wv, "CoreWebView2", None)):
            logger.info("WebView2 context menu and accelerator keys enabled (DevTools disabled).")
            return
        if hooked_state.get("hooked"):
            return

        def _on_init(sender: Any, args: Any) -> None:
            if not getattr(args, "IsSuccess", True):
                logger.error(
                    "WebView2 initialization failed: %s",
                    getattr(args, "InitializationException", "unknown error"),
                )
                return
            try:
                if apply_webview2_settings(getattr(sender, "CoreWebView2", None)):
                    logger.info(
                        "WebView2 context menu and accelerator keys enabled after init (DevTools disabled)."
                    )
            except Exception:
                logger.warning("Failed to apply WebView2 settings after init", exc_info=True)

        try:
            wv.CoreWebView2InitializationCompleted += _on_init
            hooked_state["hooked"] = True
        except Exception:
            logger.warning("Failed to hook CoreWebView2InitializationCompleted", exc_info=True)

    try:
        if getattr(native, "InvokeRequired", False):
            from System import Action  # type: ignore[import-not-found]

            native.Invoke(Action(_apply))
        else:
            _apply()
    except Exception:
        logger.warning("Failed to configure WebView2 settings on UI thread", exc_info=True)


def main() -> int:
    if not IS_WINDOWS:
        _configure_logging()
        logger.error("desktop_app.py is intended for Windows (WebView2).")
        return 1

    _set_app_user_model_id()

    mutex_handle, already_running = acquire_single_instance_mutex()
    if already_running:
        focus_existing_instance()
        return 0

    _configure_logging()

    current_pid = os.getpid()
    write_instance_state(current_pid)
    icon_handles: list[int] = []
    hooked_state: dict[str, bool] = {"hooked": False}

    try:
        import webview

        url = sys.argv[1] if len(sys.argv) > 1 else APP_URL
        STORAGE_DIR.mkdir(parents=True, exist_ok=True)
        icon_arg = str(ICON_PATH) if ICON_PATH.is_file() else None

        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        webview.settings["ALLOW_DOWNLOADS"] = True

        window = webview.create_window(
            APP_TITLE,
            url=url,
            width=1280,
            height=840,
            min_size=(900, 600),
            background_color="#0e0c0a",
            text_select=True,
            zoomable=True,
        )

        def _on_shown() -> None:
            hwnd = _get_window_hwnd(window)
            if hwnd:
                write_instance_state(current_pid, hwnd)
                _enable_dark_title_bar(hwnd)
                icon_handles.extend(_apply_window_icons(hwnd, ICON_PATH))
            _configure_webview2_on_ui_thread(window, hooked_state)

        def _on_loaded() -> None:
            _configure_webview2_on_ui_thread(window, hooked_state)

        window.events.shown += _on_shown
        window.events.loaded += _on_loaded

        logger.info("Starting WebView2 desktop window for %s", url)
        webview.start(
            gui="edgechromium",
            private_mode=False,
            storage_path=str(STORAGE_DIR),
            icon=icon_arg,
        )
        return 0
    except Exception:
        logger.exception("Desktop window failed to start")
        return 1
    finally:
        _destroy_icons(icon_handles)
        remove_instance_state(current_pid)
        release_single_instance_mutex(mutex_handle)


if __name__ == "__main__":
    sys.exit(main())
