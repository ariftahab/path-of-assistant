"""The account quota a local AI CLI reports about itself, for the usage panel in the Settings dialog."""

from __future__ import annotations

import json
import logging
import re
import subprocess
import tempfile
import time
from typing import Any

from app.agent import _cli_subprocess_kwargs, _kill_cli
from app.cli_api_keys import saved_api_keys
from app.cli_path import find_cli
from app.config import get_settings

logger = logging.getLogger(__name__)

CACHE_TTL_S = 60.0
QUOTA_TIMEOUT_S = 20
_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}


def _parse_agy(text: str) -> list[dict[str, Any]] | None:
    """`agy usage --json`: groups of models that share a weekly and a 5-hour limit. None if unreadable."""
    try:
        groups = json.loads(text)["command"]["data"]["groups"]
        parsed = [
            {
                "name": str(group["name"]),
                "limits": [
                    {
                        "window": str(bucket.get("window") or ""),
                        "name": str(bucket.get("name") or ""),
                        "remaining": min(1.0, max(0.0, float(bucket["remaining_fraction"]))),
                        "resets_at": bucket.get("reset_time") or None,
                    }
                    for bucket in group.get("buckets") or []
                    if bucket.get("remaining_fraction") is not None
                ],
            }
            for group in groups
        ]
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return [group for group in parsed if group["limits"]]


def _run(command: list[str]) -> str | None:
    """The command's output, or None when it fails or takes too long.

    The output goes to a file: a pipe stays open as long as anything the CLI started holds it, and
    reading it would then outlast the timeout.
    """
    with tempfile.TemporaryFile() as out:
        proc = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            **_cli_subprocess_kwargs(),
        )
        try:
            code = proc.wait(timeout=QUOTA_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            _kill_cli(proc)
            logger.warning("%s gave no quota within %s s", command[0], QUOTA_TIMEOUT_S)
            return None
        if code != 0:
            logger.warning("%s ended with code %s when asked for its quota", command[0], code)
            return None
        out.seek(0)
        return out.read().decode("utf-8", errors="replace")


def _mark_groups_in_use(provider: str, groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Say which groups the app's models for this CLI draw from, by family ("gemini", "claude", ...).

    When no group matches, every group counts: a warning too many beats a missing one.
    """
    settings = get_settings()
    selected = settings.selected_models.get(provider)
    families = {
        match[0].lower()
        for model in ([selected] if selected else settings.cli_models_for(provider).values())
        if (match := re.match(r"[A-Za-z]+", model or ""))
    }
    used = [bool(families & set(re.findall(r"[a-z]+", group["name"].lower()))) for group in groups]
    return [{**group, "in_use": hit or not any(used)} for group, hit in zip(groups, used)]


def cli_quota(provider: str) -> list[dict[str, Any]] | None:
    """Remaining quota per model group (cached 1 min).

    Empty when the CLI has no way to report it, None when it has one but could not be read now.
    """
    if provider != "agy":  # the only supported CLI with a non-interactive quota command
        return []
    if provider in saved_api_keys():  # the account's quota says nothing about the key
        return []
    now = time.monotonic()
    cached = _cache.get(provider)
    if cached and now - cached[0] < CACHE_TTL_S:
        return _mark_groups_in_use(provider, cached[1])
    bin_path = find_cli(get_settings().cli_bin_for(provider))
    if not bin_path:
        return None
    try:
        output = _run([bin_path, "usage", "--json"])
    except OSError as exc:
        logger.warning("Failed to read %s quota: %s", provider, exc)
        return None
    groups = _parse_agy(output) if output is not None else None
    if groups is None:
        return None
    if groups:
        _cache[provider] = (now, groups)
    return _mark_groups_in_use(provider, groups)
