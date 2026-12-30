"""Google sign-in for the Antigravity CLI (`agy`) from inside the app.

`agy login --no-browser` prints a link and waits for the code that page shows. The process stays
open between the two steps: a code only works with the link of the same process.
"""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess

from app.agent import CLI_STREAM_READ_LIMIT, _cli_subprocess_kwargs, _kill_cli
from app.cli_models import forget_account_models
from app.cli_path import find_cli
from app.config import get_settings

logger = logging.getLogger(__name__)

LINK_TIMEOUT_S = 20
CODE_TIMEOUT_S = 40
_NO_LINK = "Antigravity CLI gave no sign-in link. Check your internet connection and try again."
_SIGN_IN_LINK_RE = re.compile(r"https://accounts\.google\.com/\S+")

_proc: asyncio.subprocess.Process | None = None
_lock = asyncio.Lock()


class SignInError(Exception):
    """The CLI could not start a sign-in."""


async def _spawn(*args: str) -> asyncio.subprocess.Process:
    bin_path = find_cli(get_settings().agy_bin)
    if not bin_path:
        raise SignInError("Antigravity CLI (agy) was not found. Run Setup again to install it.")
    return await asyncio.create_subprocess_exec(
        bin_path,
        "login",
        *args,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        # In one stream: nothing reads a second pipe while the CLI waits for the code
        stderr=subprocess.STDOUT,
        limit=CLI_STREAM_READ_LIMIT,
        **_cli_subprocess_kwargs(),
    )


def cancel_sign_in() -> None:
    """End a sign-in that waits for its code."""
    global _proc
    if _proc and _proc.returncode is None:
        _kill_cli(_proc)
    _proc = None


async def _read_link(proc: asyncio.subprocess.Process) -> str:
    assert proc.stdout is not None
    while line := await proc.stdout.readline():
        if match := _SIGN_IN_LINK_RE.search(line.decode("utf-8", errors="replace")):
            return match[0]
    raise SignInError(_NO_LINK)


async def start_sign_in() -> str:
    """Start a new sign-in, ending an unfinished one, and return the Google link to open."""
    global _proc
    async with _lock:
        cancel_sign_in()
        _proc = await _spawn("--no-browser")
        try:
            return await asyncio.wait_for(_read_link(_proc), LINK_TIMEOUT_S)
        except asyncio.TimeoutError:
            cancel_sign_in()
            raise SignInError(_NO_LINK)
        except SignInError:
            cancel_sign_in()
            raise


async def finish_sign_in(code: str) -> bool:
    """Hand the code to the waiting CLI. After False the link is used up: a new sign-in is needed."""
    async with _lock:
        proc = _proc
        if proc is None or proc.returncode is not None:
            return False
        try:
            # The output is dropped: it can name the account, and the code must not reach the log
            await asyncio.wait_for(proc.communicate(code.encode("utf-8") + b"\n"), CODE_TIMEOUT_S)
        except asyncio.TimeoutError:
            logger.warning("agy did not finish the sign-in within %s s", CODE_TIMEOUT_S)
        ok = proc.returncode == 0
        if ok:
            forget_account_models()
        else:
            logger.warning("agy sign-in failed with exit code %s", proc.returncode)
        cancel_sign_in()
        return ok
