"""Path of Building 2 calc worker (Windows & Linux/macOS via LuaJIT).

Runs in its own process so a Lua error can never take the API server down.
It loads the user's installed PoB2 (via its bundled ``lua51.dll`` on Windows, or
system ``libluajit-5.1`` on Linux/macOS) through ``headless.lua`` once, then
answers JSON-line requests on stdin:

    {"op": "load", "xml": "<PathOfBuilding2>...</PathOfBuilding2>"}
    {"op": "compare", "item": "Item Class: Bows\\n..."}
    {"op": "equip", "item": "Item Class: Bows\\n...", "slot": "Weapon 1"}
    {"op": "try_tree", "variants": [{"add": [{"id": 1, "mode": 0}], "remove": [2]}]}

Every request gets exactly one JSON line back on stdout.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import json
import os
import sys
import tempfile
from pathlib import Path

HEADLESS_LUA = Path(__file__).resolve().parent / "headless.lua"
LUA_GLOBALSINDEX = -10002
# Passive respec: these take the whole request as their JSON argument
_TREE_FUNCTIONS = {"tree_state": "poa_tree_state", "try_tree": "poa_try_tree", "tree_apply": "poa_tree_apply", "instils": "poa_instils"}

_POSIX_LUAJIT_PATHS = (
    "/usr/lib/x86_64-linux-gnu/libluajit-5.1.so.2",
    "/usr/lib/x86_64-linux-gnu/libluajit-5.1.so",
    "/usr/lib/aarch64-linux-gnu/libluajit-5.1.so.2",
    "/usr/lib/aarch64-linux-gnu/libluajit-5.1.so",
    "/usr/lib64/libluajit-5.1.so.2",
    "/usr/lib64/libluajit-5.1.so",
    "/usr/lib/libluajit-5.1.so.2",
    "/usr/lib/libluajit-5.1.so",
    "/usr/local/lib/libluajit-5.1.so.2",
    "/usr/local/lib/libluajit-5.1.so",
    "/opt/homebrew/lib/libluajit-5.1.dylib",
    "/usr/local/lib/libluajit-5.1.dylib",
)

_POSIX_LUAJIT_SONAMES = (
    "libluajit-5.1.so.2",
    "libluajit-5.1.so",
    "libluajit-5.1.dylib",
)


def find_luajit_library(install_dir: Path | None = None) -> str | None:
    """Locate the LuaJIT 5.1 shared library for the current platform."""
    if sys.platform == "win32":
        if install_dir is not None:
            dll = install_dir / "lua51.dll"
            if dll.is_file():
                return str(dll)
        return None

    custom = os.environ.get("POB2_LUAJIT_LIB", "").strip()
    if custom and Path(custom).is_file():
        return custom

    for name in ("luajit-5.1", "luajit"):
        found = ctypes.util.find_library(name)
        if found:
            return found

    for candidate in _POSIX_LUAJIT_PATHS:
        if Path(candidate).is_file():
            return candidate

    for soname in _POSIX_LUAJIT_SONAMES:
        try:
            ctypes.CDLL(soname)
            return soname
        except OSError:
            continue

    # The native macOS PoB2 app ships its own: <app>/Contents/Frameworks, next to Contents/Resources/src.
    # Only when it loads: it is built for Apple Silicon and an Intel Python cannot use it
    if sys.platform == "darwin" and install_dir is not None:
        for bundled in sorted((install_dir.parent.parent / "Frameworks").glob("libluajit-5.1*.dylib")):
            try:
                ctypes.CDLL(str(bundled))
                return str(bundled)
            except OSError:
                continue

    return None


class LuaJit:
    def __init__(self, install_dir: Path) -> None:
        if sys.platform == "win32":
            os.add_dll_directory(str(install_dir))
            lib = ctypes.CDLL(str(install_dir / "lua51.dll"))
        else:
            lib_path = find_luajit_library(install_dir)
            if not lib_path:
                raise RuntimeError(
                    "LuaJIT shared library (libluajit-5.1) was not found. "
                    "Install it (e.g. libluajit-5.1-2 / luajit) or set POB2_LUAJIT_LIB."
                )
            rtld_global = getattr(ctypes, "RTLD_GLOBAL", 0)
            lib = ctypes.CDLL(lib_path, mode=rtld_global)
        lib.luaL_newstate.restype = ctypes.c_void_p
        lib.luaL_openlibs.argtypes = [ctypes.c_void_p]
        lib.luaL_loadbuffer.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p]
        lib.lua_pcall.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lib.lua_tolstring.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_size_t)]
        lib.lua_tolstring.restype = ctypes.c_char_p
        lib.lua_settop.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.lua_getfield.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p]
        lib.lua_pushlstring.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
        self.lib = lib
        self.state = lib.luaL_newstate()
        lib.luaL_openlibs(self.state)

    def _error(self) -> str:
        err = self.lib.lua_tolstring(self.state, -1, None)
        self.lib.lua_settop(self.state, 0)
        return err.decode("utf-8", errors="replace") if err else "unknown Lua error"

    def run(self, code: str) -> None:
        data = code.encode("utf-8")
        if self.lib.luaL_loadbuffer(self.state, data, len(data), b"poa") != 0:
            raise RuntimeError(self._error())
        if self.lib.lua_pcall(self.state, 0, 0, 0) != 0:
            raise RuntimeError(self._error())

    def call(self, function: str, arg: str) -> str:
        self.lib.lua_getfield(self.state, LUA_GLOBALSINDEX, function.encode("ascii"))
        data = arg.encode("utf-8")
        self.lib.lua_pushlstring(self.state, data, len(data))
        if self.lib.lua_pcall(self.state, 1, 1, 0) != 0:
            raise RuntimeError(self._error())
        out = self.lib.lua_tolstring(self.state, -1, None)
        self.lib.lua_settop(self.state, 0)
        return out.decode("utf-8", errors="replace") if out else "{}"


def _ascii_path(path: Path) -> str | None:
    """LuaJIT opens files with the ANSI API, so hand it an ASCII (8.3 short) path or nothing."""
    text = str(path)
    if text.isascii():
        return text
    try:
        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(text, buf, len(buf)) and buf.value.isascii():
            return buf.value
    except (AttributeError, OSError):
        pass
    return None


def _user_path() -> str:
    """A fixed scratch folder for PoB2's user files, so the real Settings.xml is never touched."""
    folder = Path(tempfile.gettempdir()) / "path-of-assistant-pob2"
    try:
        folder.mkdir(exist_ok=True)
    except OSError:
        return ""
    if sys.platform != "win32":
        return str(folder).rstrip("/") + "/"
    ascii_folder = _ascii_path(folder)
    return (ascii_folder.replace("\\", "/") + "/") if ascii_folder else ""


def boot(install_dir: Path) -> LuaJit:
    # PoB2 loads Data/, Modules/ and its C modules relative to its own folder, so every
    # path Lua sees is relative to the install (safe even with non-ASCII user names).
    os.chdir(install_dir)
    lua = LuaJit(install_dir)
    if sys.platform == "win32":
        cpath_prefix = "./?.dll;"
    else:
        cpath_prefix = "./?.so;/usr/local/lib/lua/5.1/?.so;/usr/lib/lua/5.1/?.so;"
    lua.run(
        'package.path = "lua/?.lua;lua/?/init.lua;runtime/lua/?.lua;runtime/lua/?/init.lua;'
        '../runtime/lua/?.lua;../runtime/lua/?/init.lua;" .. package.path\n'
        f'package.cpath = "{cpath_prefix}" .. package.cpath\n'
        f"POA_USER_PATH = [[{_user_path()}]]\n"
    )
    # Load our wrapper from memory instead of dofile(<absolute path>) for the same reason.
    lua.run(HEADLESS_LUA.read_text(encoding="utf-8"))
    return lua


def _reply(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


def main() -> int:
    if len(sys.argv) < 2:
        _reply({"ok": False, "error": "usage: worker.py <PoB2 install dir>"})
        return 2
    try:
        lua = boot(Path(sys.argv[1]))
    except Exception as exc:  # noqa: BLE001 - report any boot failure to the parent
        _reply({"ok": False, "ready": False, "error": f"PoB2 failed to start: {exc}"})
        return 1
    _reply({"ok": True, "ready": True})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            op = req.get("op")
            if op == "load":
                _reply(json.loads(lua.call("poa_load_build", str(req.get("xml") or ""))))
            elif op == "compare":
                _reply(json.loads(lua.call("poa_compare", str(req.get("item") or ""))))
            elif op == "equip":
                arg = json.dumps({"item": str(req.get("item") or ""), "slot": str(req.get("slot") or "")})
                _reply(json.loads(lua.call("poa_equip", arg)))
            elif op == "damage_skill":
                _reply(json.loads(lua.call("poa_damage_skill", json.dumps({"prefer": str(req.get("prefer") or "")}))))
            elif op == "main_skill":
                _reply(json.loads(lua.call("poa_main_skill", "")))
            elif op == "without_barrage":
                _reply(json.loads(lua.call("poa_without_barrage", "")))
            elif op == "audit":
                _reply(json.loads(lua.call("poa_audit", "")))
            elif op == "item_mods":
                _reply(json.loads(lua.call("poa_item_mods", str(req.get("item") or ""))))
            elif op == "gems":
                _reply(json.loads(lua.call("poa_gems", "")))
            elif op == "try_supports":
                arg = json.dumps({k: req.get(k) for k in ("group", "variants", "budget_ms")})
                _reply(json.loads(lua.call("poa_try_supports", arg)))
            elif op == "try_buffs":
                arg = json.dumps({k: v for k, v in req.items() if k != "op"})
                _reply(json.loads(lua.call("poa_try_buffs", arg)))
            elif op == "support_conditions":
                _reply(json.loads(lua.call("poa_support_conditions", json.dumps({"group": req.get("group")}))))
            elif op == "runes":
                arg = json.dumps({k: req[k] for k in ("variants", "budget_ms") if k in req})
                _reply(json.loads(lua.call("poa_runes", arg)))
            elif op == "finish":
                arg = json.dumps({k: v for k, v in req.items() if k != "op"})
                _reply(json.loads(lua.call("poa_finish", arg)))
            elif op == "skills":
                _reply(json.loads(lua.call("poa_skills", "")))
            elif op == "try_mods":
                arg = json.dumps({"slot": str(req.get("slot") or ""), "variants": req.get("variants") or []})
                _reply(json.loads(lua.call("poa_try_mods", arg)))
            elif op == "trade_weights":
                _reply(json.loads(lua.call("poa_trade_weights", json.dumps(req.get("params") or {}))))
            elif op in _TREE_FUNCTIONS:
                arg = json.dumps({k: v for k, v in req.items() if k != "op"})
                _reply(json.loads(lua.call(_TREE_FUNCTIONS[op], arg)))
            else:
                _reply({"ok": False, "error": f"unknown op: {op}"})
        except Exception as exc:  # noqa: BLE001 - one bad request must not kill the worker
            _reply({"ok": False, "error": str(exc)[:500]})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
