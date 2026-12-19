"""Unit tests for backend/desktop_app.py focus, single-instance, and WebView2 settings logic."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import desktop_app  # noqa: E402


class _FakeUser32:
    """Minimal fake Win32 user32 DLL for cross-platform focus & PID-verification tests."""

    def __init__(self, windows: dict[int, dict]) -> None:
        # windows[hwnd] = {"pid": int, "title": str, "iconic": bool}
        self.windows = windows
        self.show_calls: list[tuple[int, int]] = []
        self.foreground_calls: list[int] = []

    def _raw(self, hwnd) -> int:
        return int(getattr(hwnd, "value", hwnd) or 0)

    def IsWindow(self, hwnd) -> int:
        return 1 if self._raw(hwnd) in self.windows else 0

    def IsIconic(self, hwnd) -> int:
        entry = self.windows.get(self._raw(hwnd))
        return 1 if (entry and entry.get("iconic")) else 0

    def ShowWindow(self, hwnd, cmd: int) -> int:
        self.show_calls.append((self._raw(hwnd), int(cmd)))
        return 1

    def SetForegroundWindow(self, hwnd) -> int:
        self.foreground_calls.append(self._raw(hwnd))
        return 1

    def GetWindowThreadProcessId(self, hwnd, pid_ptr) -> int:
        entry = self.windows.get(self._raw(hwnd))
        pid = entry["pid"] if entry else 0
        # ctypes.byref(DWORD(0)) exposes _obj
        pid_ptr._obj.value = pid
        return 1

    def GetWindowTextLengthW(self, hwnd) -> int:
        entry = self.windows.get(self._raw(hwnd))
        return len(entry["title"]) if entry else 0

    def GetWindowTextW(self, hwnd, buf, max_count: int) -> int:
        entry = self.windows.get(self._raw(hwnd))
        title = entry["title"] if entry else ""
        buf.value = title[: max_count - 1]
        return len(buf.value)

    def EnumWindows(self, callback, lparam: int) -> int:
        for hwnd in list(self.windows.keys()):
            if not callback(hwnd, lparam):
                break
        return 1


def _install_fake_user32(monkeypatch: pytest.MonkeyPatch, fake: _FakeUser32) -> None:
    monkeypatch.setattr(desktop_app, "_init_win32", lambda: True)
    monkeypatch.setattr(desktop_app, "_user32", fake)
    monkeypatch.setattr(desktop_app, "_WNDENUMPROC", lambda fn: fn)


def test_focus_window_does_not_restore_when_not_minimized(monkeypatch: pytest.MonkeyPatch) -> None:
    """Relaunching while maximized or normal must NOT call SW_RESTORE (preserves maximized state)."""
    fake = _FakeUser32({101: {"pid": 4242, "title": desktop_app.APP_TITLE, "iconic": False}})
    _install_fake_user32(monkeypatch, fake)

    assert desktop_app.focus_window(101) is True
    assert fake.show_calls == []
    assert fake.foreground_calls == [101]


def test_focus_window_restores_only_when_minimized(monkeypatch: pytest.MonkeyPatch) -> None:
    """Relaunching while minimized (IsIconic=True) must restore and foreground the window."""
    fake = _FakeUser32({202: {"pid": 4242, "title": desktop_app.APP_TITLE, "iconic": True}})
    _install_fake_user32(monkeypatch, fake)

    assert desktop_app.focus_window(202) is True
    assert fake.show_calls == [(202, desktop_app.SW_RESTORE)]
    assert fake.foreground_calls == [202]


def test_find_instance_hwnd_ignores_unrelated_window_with_same_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unrelated process whose window shares the exact title must never match."""
    fake = _FakeUser32({
        301: {"pid": 9999, "title": desktop_app.APP_TITLE, "iconic": False},
    })
    _install_fake_user32(monkeypatch, fake)

    assert desktop_app.find_instance_hwnd(expected_pid=4242, recorded_hwnd=301) == 0
    assert desktop_app.find_instance_hwnd(expected_pid=4242, recorded_hwnd=0) == 0


def test_find_instance_hwnd_matches_only_owning_pid_via_enumeration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When both an unrelated window and our app have the same title, only our PID matches."""
    fake = _FakeUser32({
        401: {"pid": 9999, "title": desktop_app.APP_TITLE, "iconic": False},
        402: {"pid": 4242, "title": desktop_app.APP_TITLE, "iconic": False},
    })
    _install_fake_user32(monkeypatch, fake)

    assert desktop_app.find_instance_hwnd(expected_pid=4242, recorded_hwnd=0) == 402


def test_focus_existing_instance_uses_pid_state_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state_file = tmp_path / "desktop_app.pid"
    desktop_app.write_instance_state(pid=4242, hwnd=505, path=state_file)

    fake = _FakeUser32({
        504: {"pid": 1111, "title": desktop_app.APP_TITLE, "iconic": False},
        505: {"pid": 4242, "title": desktop_app.APP_TITLE, "iconic": False},
    })
    _install_fake_user32(monkeypatch, fake)

    assert desktop_app.focus_existing_instance(path=state_file) is True
    assert fake.foreground_calls == [505]
    assert fake.show_calls == []


def test_remove_instance_state_only_removes_own_pid(tmp_path: Path) -> None:
    state_file = tmp_path / "desktop_app.pid"
    desktop_app.write_instance_state(pid=4242, hwnd=505, path=state_file)

    desktop_app.remove_instance_state(expected_pid=9999, path=state_file)
    assert state_file.is_file()
    assert desktop_app.read_instance_state(state_file) == (4242, 505)

    desktop_app.remove_instance_state(expected_pid=4242, path=state_file)
    assert not state_file.exists()


def test_acquire_single_instance_mutex_detects_already_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed: list[int] = []

    class _FakeKernel32:
        def __init__(self) -> None:
            self.calls = 0

        def CreateMutexW(self, _attrs, _initial_owner, _name):
            self.calls += 1
            return 777 if self.calls == 1 else 888

        def CloseHandle(self, handle):
            closed.append(int(getattr(handle, "value", handle)))
            return 1

    fake_k32 = _FakeKernel32()
    errors = iter([0, desktop_app.ERROR_ALREADY_EXISTS])
    monkeypatch.setattr(desktop_app, "_init_win32", lambda: True)
    monkeypatch.setattr(desktop_app, "_kernel32", fake_k32)
    monkeypatch.setattr(desktop_app.ctypes, "get_last_error", lambda: next(errors))

    handle1, exists1 = desktop_app.acquire_single_instance_mutex("Local\\TestMutex")
    assert handle1 == 777
    assert exists1 is False

    handle2, exists2 = desktop_app.acquire_single_instance_mutex("Local\\TestMutex")
    assert handle2 is None
    assert exists2 is True
    assert closed == [888]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named mutex integration test")
def test_real_windows_named_mutex_blocks_second_instance() -> None:
    mutex_name = f"Local\\PathOfAssistant.Test.{uuid.uuid4().hex}"
    handle1, exists1 = desktop_app.acquire_single_instance_mutex(mutex_name)
    try:
        assert handle1 is not None
        assert exists1 is False

        handle2, exists2 = desktop_app.acquire_single_instance_mutex(mutex_name)
        assert handle2 is None
        assert exists2 is True
    finally:
        desktop_app.release_single_instance_mutex(handle1)


def test_apply_webview2_settings_enables_menus_and_shortcuts_without_devtools() -> None:
    settings = SimpleNamespace(
        AreDefaultContextMenusEnabled=False,
        AreBrowserAcceleratorKeysEnabled=False,
        AreDevToolsEnabled=True,
    )
    core = SimpleNamespace(Settings=settings)

    assert desktop_app.apply_webview2_settings(core) is True
    assert settings.AreDefaultContextMenusEnabled is True
    assert settings.AreBrowserAcceleratorKeysEnabled is True
    assert settings.AreDevToolsEnabled is False
    assert desktop_app.apply_webview2_settings(None) is False
