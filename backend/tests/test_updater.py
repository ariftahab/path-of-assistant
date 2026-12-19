"""Tests for the update checker and safe updater."""

import io
import stat
import subprocess
import zipfile

import pytest
from fastapi.testclient import TestClient

from app import main as main_mod
from app import updater


def _build_zip(files: dict[str, bytes], top: str = "ariftahab-path-of-assistant-abc123") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for rel, content in files.items():
            zf.writestr(f"{top}/{rel}", content)
    return buf.getvalue()


def test_is_newer_version():
    assert updater.is_newer_version("1.5.2", "1.5.1") is True
    assert updater.is_newer_version("v1.10.0", "1.9.9") is True
    assert updater.is_newer_version("v2.0", "1.9.9") is True
    assert updater.is_newer_version("v1.5.1", "1.5.1") is False
    assert updater.is_newer_version("1.5.0", "1.5.1") is False


def test_is_protected_path():
    assert updater.is_protected_path(".env") is True
    assert updater.is_protected_path("backend/.env") is True
    assert updater.is_protected_path("backend/data/sessions.db") is True
    assert updater.is_protected_path("backend/data/sessions.db-wal") is True
    assert updater.is_protected_path("backend/data/app_settings.json") is True
    assert updater.is_protected_path("backend/data/pob_builds/hero.xml") is True
    assert updater.is_protected_path("backend/data/debug.log") is True
    assert updater.is_protected_path("backend/.venv/Scripts/python.exe") is True
    assert updater.is_protected_path("frontend/node_modules/next/package.json") is True
    assert updater.is_protected_path("backend/app/main.py") is False
    assert updater.is_protected_path("frontend/src/app/page.tsx") is False


def test_allowed_https_url():
    assert updater._is_allowed_https_url("https://api.github.com/repos/a/b/zipball/v1.5.2") is True
    assert updater._is_allowed_https_url("https://codeload.github.com/a/b/legacy.zip/refs/tags/v1.5.2") is True
    assert updater._is_allowed_https_url("http://github.com/a/b.zip") is False
    assert updater._is_allowed_https_url("https://evil.example/payload.zip") is False


def test_safe_extract_and_apply_zip_preserves_protected_files(tmp_path):
    (tmp_path / "backend" / "data").mkdir(parents=True)
    (tmp_path / "backend" / ".env").write_text("SECRET=keep\n", encoding="utf-8")
    (tmp_path / "backend" / "data" / "sessions.db").write_bytes(b"db-keep")
    (tmp_path / "backend" / "requirements.txt").write_text("fastapi>=0.115.0\n", encoding="utf-8")

    payload = _build_zip(
        {
            "backend/app/main.py": b"# updated\n",
            "backend/requirements.txt": b"fastapi>=0.115.0\n",
            "backend/.env": b"SECRET=overwrite\n",
            "backend/data/sessions.db": b"db-wiped",
            "frontend/package.json": b'{"name": "fe"}',
        }
    )

    changed = updater._safe_extract_and_apply_zip(payload, tmp_path)
    assert changed == {"backend/app/main.py", "frontend/package.json"}
    assert (tmp_path / "backend" / "app" / "main.py").read_bytes() == b"# updated\n"
    assert (tmp_path / "backend" / ".env").read_text(encoding="utf-8") == "SECRET=keep\n"
    assert (tmp_path / "backend" / "data" / "sessions.db").read_bytes() == b"db-keep"


def test_safe_extract_rejects_traversal_and_symlinks(tmp_path):
    bad_traversal = _build_zip(
        {
            "backend/app/main.py": b"ok",
            "../escape.txt": b"bad",
        }
    )
    with pytest.raises(RuntimeError, match="unsafe file path"):
        updater._safe_extract_and_apply_zip(bad_traversal, tmp_path)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("repo-123/backend/app/link.py")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(RuntimeError, match="symlink"):
        updater._safe_extract_and_apply_zip(buf.getvalue(), tmp_path)


def test_zip_update_is_undone_when_a_file_cannot_be_replaced(tmp_path, monkeypatch):
    (tmp_path / "backend" / "app").mkdir(parents=True)
    (tmp_path / "backend" / "app" / "main.py").write_bytes(b"old main")
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend" / "package.json").write_bytes(b"old package")
    payload = _build_zip(
        {"backend/app/main.py": b"new", "backend/app/added.py": b"new", "frontend/package.json": b"new"}
    )
    real_replace = updater.os.replace

    def locked(src, dst):
        if str(dst).endswith("package.json"):
            raise PermissionError("file in use")
        real_replace(src, dst)

    monkeypatch.setattr(updater.os, "replace", locked)
    with pytest.raises(RuntimeError, match="was undone"):
        updater._safe_extract_and_apply_zip(payload, tmp_path)
    files = {f.relative_to(tmp_path).as_posix(): f.read_bytes() for f in tmp_path.rglob("*") if f.is_file()}
    assert files == {"backend/app/main.py": b"old main", "frontend/package.json": b"old package"}


def test_zip_update_removes_frontend_sources_the_release_dropped(tmp_path):
    (tmp_path / "frontend" / "src").mkdir(parents=True)
    (tmp_path / "frontend" / "src" / "Old.tsx").write_bytes(b"old")
    (tmp_path / "my-notes.txt").write_bytes(b"mine")
    payload = _build_zip({"backend/app/main.py": b"x", "frontend/package.json": b"{}"})
    assert "frontend/src/Old.tsx" in updater._safe_extract_and_apply_zip(payload, tmp_path)
    assert not (tmp_path / "frontend" / "src" / "Old.tsx").exists()
    assert (tmp_path / "my-notes.txt").exists()


def _git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd, check=True, capture_output=True,
    )


@pytest.fixture
def git_copy(tmp_path):
    """A clone that is one commit behind its origin."""
    origin, copy = tmp_path / "origin", tmp_path / "copy"
    origin.mkdir()
    _git(origin, "init", "-b", "main")
    (origin / "a.txt").write_text("1", encoding="utf-8")
    _git(origin, "add", ".")
    _git(origin, "commit", "-m", "one")
    _git(tmp_path, "clone", str(origin), str(copy))
    (origin / "a.txt").write_text("2", encoding="utf-8")
    _git(origin, "commit", "-am", "two")
    return copy


def test_git_update_pulls_main_and_ignores_untracked_files(git_copy):
    (git_copy / "mine.txt").write_text("x", encoding="utf-8")
    assert updater._apply_git_update(git_copy) == {"a.txt"}
    assert (git_copy / "a.txt").read_text(encoding="utf-8") == "2"
    with pytest.raises(RuntimeError, match="nothing new"):
        updater._apply_git_update(git_copy)


def test_git_update_refuses_local_changes_and_other_branches(git_copy):
    (git_copy / "a.txt").write_text("edited", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Local git changes"):
        updater._apply_git_update(git_copy)
    _git(git_copy, "checkout", "-b", "feature")
    with pytest.raises(RuntimeError, match="'feature'"):
        updater._apply_git_update(git_copy)


def test_post_update_installs_new_npm_packages_before_building(tmp_path, monkeypatch):
    (tmp_path / "frontend" / "node_modules").mkdir(parents=True)
    ran = []
    monkeypatch.setattr(updater.shutil, "which", lambda name: name)
    monkeypatch.setattr(
        updater, "_run_cmd",
        lambda cmd, *_a, **_kw: ran.append(cmd[1]) or subprocess.CompletedProcess(cmd, 0, "", ""),
    )
    assert updater._post_update_steps(tmp_path, {"frontend/package-lock.json"}) == []
    assert ran == ["ci", "run"]
    ran.clear()
    updater._post_update_steps(tmp_path, {"frontend/src/a.tsx"})
    assert ran == ["run"]


def test_windows_leaves_pip_to_the_launcher(tmp_path, monkeypatch):
    monkeypatch.setattr(updater.sys, "platform", "win32")
    monkeypatch.setattr(updater, "_run_cmd", lambda *_a, **_kw: pytest.fail("pip must not run in the server"))
    updater._post_update_steps(tmp_path, {"backend/requirements.txt"})
    flag = tmp_path / updater.RESTART_FLAG
    assert flag.read_text(encoding="utf-8") == "pip"
    updater.clear_restart_flag(tmp_path)
    assert flag.exists()
    flag.write_text("restart", encoding="utf-8")
    updater.clear_restart_flag(tmp_path)
    assert not flag.exists()


def test_update_route_blocks_cross_origin():
    client = TestClient(main_mod.app)
    res = client.post("/api/update", headers={"Origin": "https://evil.example"})
    assert res.status_code == 403


@pytest.mark.anyio
async def test_apply_update_zip_end_to_end(tmp_path, monkeypatch):
    updater._status_cache.clear()
    payload = _build_zip(
        {
            "backend/app/main.py": b'version="1.5.2"\n',
            "backend/requirements.txt": b"fastapi>=0.115.0\n",
            "frontend/package.json": b'{"name": "fe"}',
        }
    )

    async def fake_fetch(_current):
        return (
            {
                "tag_name": "v1.5.2",
                "version": "1.5.2",
                "html_url": "https://github.com/ariftahab/path-of-assistant/releases/tag/v1.5.2",
                "zipball_url": "https://api.github.com/repos/ariftahab/path-of-assistant/zipball/v1.5.2",
            },
            None,
        )

    async def fake_download(_url, _current):
        return payload

    monkeypatch.setattr(updater, "_fetch_latest_release", fake_fetch)
    monkeypatch.setattr(updater, "_download_zipball", fake_download)
    monkeypatch.setattr(updater.shutil, "which", lambda _name: None)

    result = await updater.apply_update("1.5.1", root=tmp_path)
    assert result["status"] == "updated"
    assert result["method"] == "zip"
    assert result["version"] == "1.5.2"
    assert result["restart_required"] is True
    assert (tmp_path / "backend" / "app" / "main.py").read_bytes() == b'version="1.5.2"\n'

    # Until the restart, the old server must not offer or run the same update again
    status = await updater.check_update_status("1.5.1", root=tmp_path)
    assert status["state"] == "restart_pending" and status["latest"] == "1.5.2"
    again = await updater.apply_update("1.5.1", root=tmp_path)
    assert again["status"] == "failed" and "already installed" in again["message"]
