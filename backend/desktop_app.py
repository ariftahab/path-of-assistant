"""Path of Assistant — Native Windows Desktop Window (WebView2 via pywebview).

Replaces launching a full Chrome/Edge `--app` profile with a lightweight
standalone WebView2 window using the `pywebview` dependency already bundled
for the in-game overlay:
- Lower memory footprint (no full browser profile or extensions loaded)
- Zero browser chrome (no address bar or tabs)
- External links open in the user's default system browser
- Dark Windows title bar, custom app icon, persistent localStorage, and
  single-instance window focus
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

import webview

APP_TITLE = "Path of Assistant"
APP_URL = "http://127.0.0.1:8765"


def _focus_existing_window() -> bool:
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.WinDLL("user32")
        hwnd = user32.FindWindowW(None, APP_TITLE)
        if hwnd:
            SW_RESTORE = 9
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        pass
    return False


def _enable_dark_title_bar() -> None:
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.WinDLL("user32")
        dwmapi = ctypes.WinDLL("dwmapi")
        hwnd = user32.FindWindowW(None, APP_TITLE)
        if not hwnd:
            return
        value = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11 / Win10)
            dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_int(attr),
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
    except Exception:
        pass


def main() -> None:
    if _focus_existing_window():
        return

    url = sys.argv[1] if len(sys.argv) > 1 else APP_URL
    backend_dir = Path(__file__).resolve().parent
    repo_root = backend_dir.parent
    storage_dir = backend_dir / "data" / "webview_profile"
    storage_dir.mkdir(parents=True, exist_ok=True)

    icon_path = repo_root / "assets" / "poe2-oracle.ico"
    icon_arg = str(icon_path) if icon_path.is_file() else None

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
    window.events.shown += _enable_dark_title_bar

    webview.start(
        gui="edgechromium",
        private_mode=False,
        storage_path=str(storage_dir),
        icon=icon_arg,
    )


if __name__ == "__main__":
    main()
