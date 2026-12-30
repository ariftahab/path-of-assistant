"""API keys the user saves in Settings: each makes one CLI run on the key instead of its signed-in account.

The CLI, its tools and its prompt stay the same; it only gets the key in its environment.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.tools import trade_price

API_KEYS_KEY = "api_keys"


@dataclass(frozen=True)
class KeySupport:
    """How a CLI takes a key, and the address of another provider when it can use one."""

    label: str  # whose key it is
    env: str
    extra_env: dict[str, str] = field(default_factory=dict)
    args: tuple[str, ...] = ()
    url_env: str = ""
    url_arg: str = ""  # a `-c` override with {url}
    url_has_v1: bool = False  # the CLI wants the address with its /v1

    @property
    def takes_address(self) -> bool:
        return bool(self.url_env or self.url_arg)


SUPPORT: dict[str, KeySupport] = {
    # `--settings` holds for this run only: the user's own `agy` keeps its Google account
    "agy": KeySupport("Google Gemini", "GEMINI_API_KEY", args=("--settings", '{"modelProvider":"gemini"}')),
    "codex": KeySupport("OpenAI", "CODEX_API_KEY", url_arg="openai_base_url={url}", url_has_v1=True),
    # An empty token: one from the user's own environment would win over the key
    "claude": KeySupport("Anthropic", "ANTHROPIC_API_KEY", {"ANTHROPIC_AUTH_TOKEN": ""}, url_env="ANTHROPIC_BASE_URL"),
    "opencode": KeySupport("OpenCode Zen", "OPENCODE_API_KEY"),
    "cursor": KeySupport("Cursor", "CURSOR_API_KEY"),
    "copilot": KeySupport("GitHub", "COPILOT_GITHUB_TOKEN"),
    "qwen": KeySupport("OpenAI / Qwen", "OPENAI_API_KEY", args=("--auth-type", "openai"), url_env="OPENAI_BASE_URL", url_has_v1=True),
    "amp": KeySupport("Amp", "AMP_API_KEY"),
    # The provider itself is the one chosen in `goose configure`
    "goose": KeySupport("Goose", "GOOSE_PROVIDER__API_KEY", url_env="GOOSE_PROVIDER__HOST"),
    # Built-in HTTP provider: works with Ollama and any OpenAI-compatible endpoint
    "ollama": KeySupport("OpenAI-compatible / Ollama", "OLLAMA_API_KEY", url_env="OLLAMA_BASE_URL", url_has_v1=True),
}


def saved_api_keys() -> dict[str, dict[str, str]]:
    try:
        data = json.loads(trade_price.SETTINGS_FILE.read_text(encoding="utf-8"))
        saved = data[API_KEYS_KEY].items()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}
    return {
        cli: {"key": api["key"], "base_url": str(api.get("base_url") or "")}
        for cli, api in saved
        if cli in SUPPORT and isinstance(api, dict) and isinstance(api.get("key"), str) and api["key"]
    }


def api_key_env(cli: str) -> dict[str, str]:
    """Environment that makes this CLI use the saved key; empty without one."""
    api = saved_api_keys().get(cli)
    if not api:
        return {}
    how = SUPPORT[cli]
    env = {how.env: api["key"], **how.extra_env}
    if how.url_env and api["base_url"]:
        env[how.url_env] = api["base_url"]
        if cli == "claude":  # sites that resell models read the key from either header
            env["ANTHROPIC_AUTH_TOKEN"] = api["key"]
    return env


def api_key_args(cli: str) -> list[str]:
    """Arguments this CLI needs next to the key; empty without one."""
    api = saved_api_keys().get(cli)
    if not api:
        return []
    how = SUPPORT[cli]
    return [*how.args, *(["-c", how.url_arg.format(url=api["base_url"])] if how.url_arg and api["base_url"] else [])]


def checked_api_key(cli: str, key: str | None, base_url: str) -> dict[str, str] | None:
    """The key and address to save, or None to remove them. ``key`` None keeps the saved one.

    Raises ValueError; the message never repeats the key.
    """
    key = saved_api_keys().get(cli, {}).get("key", "") if key is None else key.strip()
    if not key:
        return None
    if not re.fullmatch(r"[\x21-\x7e]{8,500}", key):
        raise ValueError("This does not look like an API key.")
    url = base_url.strip() if SUPPORT[cli].takes_address else ""
    if url and "://" not in url:
        url = "https://" + url
    # People paste the full endpoint; the CLIs add that part themselves
    url = re.sub(r"(/chat/completions|/responses|/messages)?/*$", "", url)
    if SUPPORT[cli].url_has_v1:
        url = re.sub(r"^(https?://[^/]+)$", r"\1/v1", url)
    else:
        url = re.sub(r"/v1$", "", url)
    # Only plain characters: on Windows the address can pass through a .cmd file
    if url and not re.fullmatch(r"https?://[A-Za-z0-9.\-\[\]:]+(/[A-Za-z0-9._~/-]*)?", url):
        raise ValueError("This address is not valid. Example: https://api.example.com")
    return {"key": key, "base_url": url}


def api_key_status() -> dict[str, dict[str, Any]]:
    """For the Settings dialog: never a key itself, only its end, so the user can tell which one is saved."""
    saved = saved_api_keys()
    return {
        cli: {
            "label": how.label,
            "takes_address": how.takes_address,
            "key_end": saved[cli]["key"][-4:] if cli in saved else "",
            "base_url": saved.get(cli, {}).get("base_url", ""),
        }
        for cli, how in SUPPORT.items()
    }
