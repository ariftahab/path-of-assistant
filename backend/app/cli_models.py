"""The models each local AI CLI offers, for the model pickers in the Settings dialog."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import time
from collections.abc import Callable

from app.cli_api_keys import api_key_args, api_key_env, saved_api_keys
from app.cli_path import find_cli
from app.config import get_settings

logger = logging.getLogger(__name__)

ModelList = list[dict[str, str]]

CACHE_TTL_S = 300.0
LIST_TIMEOUT_S = 20
_cache: dict[str, tuple[float, ModelList]] = {}

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_CURSOR_LINE_RE = re.compile(r"^([A-Za-z0-9][\w.:/\[\]=,-]*)\s+-\s+(.+)$")


def _unique(pairs: list[tuple[str, str]]) -> ModelList:
    models: dict[str, str] = {}
    for model_id, label in pairs:
        if model_id and model_id not in models:
            models[model_id] = label or model_id
    return [{"id": model_id, "label": label} for model_id, label in models.items()]


def _parse_agy(text: str) -> ModelList:
    """`agy models`: one "id<TAB>label" per line."""
    rows = (line.split("\t", 1) for line in text.splitlines() if "\t" in line)
    return _unique([(model_id.strip(), label.strip()) for model_id, label in rows])


def _parse_codex(text: str) -> ModelList:
    """`codex debug models`: the catalog as JSON; hidden models are for Codex's own use."""
    try:
        models = json.loads(text)["models"]
        return _unique(
            [
                (str(m["slug"]), str(m.get("display_name") or ""))
                for m in models
                if m.get("visibility", "list") == "list"
            ]
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return []


def _parse_opencode(text: str) -> ModelList:
    """`opencode models`: one "provider/model" per line."""
    lines = (line.strip() for line in text.splitlines())
    return _unique([(line, line) for line in lines if "/" in line and not re.search(r"\s", line)])


def _parse_cursor(text: str) -> ModelList:
    """`agent models`: "id - Label" lines, the active ones marked "(current)" or "(default)"."""
    matches = (_CURSOR_LINE_RE.match(line.strip()) for line in text.splitlines())
    return _unique(
        [(m.group(1), re.sub(r"\s*\((?:current|default)[^)]*\)", "", m.group(2)).strip()) for m in matches if m]
    )


# CLIs that can list their models. The others take a typed model name in Settings.
_LISTERS: dict[str, tuple[list[str], Callable[[str], ModelList]]] = {
    "agy": (["models"], _parse_agy),
    "codex": (["debug", "models"], _parse_codex),
    "opencode": (["models"], _parse_opencode),
    "cursor": (["models"], _parse_cursor),
}
# Claude Code has no list command, but these aliases always mean the latest model of each kind.
_CLAUDE_ALIASES = [("haiku", "Haiku"), ("sonnet", "Sonnet"), ("opus", "Opus"), ("fable", "Fable")]


# Models of `agy` this Google account does not have -> the one used instead. Happens with the
# Gemini Neon defaults of .env.example on a free account, or when a paid plan ends.
_substitutes: dict[str, str] = {}


def usable_model(provider: str, model: str) -> str:
    """The model to ask for: ``model``, or its substitute once the account turned out not to have it."""
    return _substitutes.get(model, model) if provider == "agy" else model


def find_substitute(model: str) -> str | None:
    """Pick and remember an `agy` model this account does have, with the same effort ("-high") if possible.

    Gemini Hydrogen first, the model Setup configures for new installs.
    """
    offered = [m["id"] for m in list_cli_models("agy")]
    if not offered or model in offered:
        return None
    effort = model.rsplit("-", 1)[-1]
    best = min(offered, key=lambda m: (not m.endswith(f"-{effort}"), "hydrogen" not in m))
    _substitutes[model] = best
    logger.info("This account has no %s; using %s", model, best)
    return best


def forget_account_models(provider: str = "agy") -> None:
    """After a sign-in or a new API key: another account can have other models."""
    if provider == "agy":
        _substitutes.clear()
    _cache.pop(provider, None)


def list_cli_models(provider: str) -> ModelList:
    """Selectable models of one CLI (cached 5 min), or the ones set in ``.env`` when it cannot list them."""
    if provider == "claude":
        return _unique(_CLAUDE_ALIASES)

    now = time.monotonic()
    cached = _cache.get(provider)
    if cached and now - cached[0] < CACHE_TTL_S:
        return list(cached[1])

    settings = get_settings()
    if provider == "ollama":
        from app.local_llm import list_local_llm_models

        saved = saved_api_keys().get("ollama") or {}
        base_url = saved.get("base_url") or settings.ollama_base_url
        api_key = saved.get("key") or settings.ollama_api_key
        models = list_local_llm_models(base_url, api_key=api_key)
        if models:
            _cache[provider] = (now, models)
            return list(models)
        return _unique([(m, m) for m in settings.cli_models_for(provider).values()])

    bin_path = find_cli(settings.cli_bin_for(provider))
    if bin_path and provider in _LISTERS:
        args, parse = _LISTERS[provider]
        try:
            proc = subprocess.run(
                [bin_path, *api_key_args(provider), *args],
                env={**os.environ, **api_key_env(provider)},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=LIST_TIMEOUT_S,
                encoding="utf-8",
                errors="replace",
            )
            models = parse(_ANSI_RE.sub("", proc.stdout or "")) if proc.returncode == 0 else []
            if models:
                _cache[provider] = (now, models)
                return list(models)
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("Failed to list %s models: %s", provider, exc)

    return _unique([(m, m) for m in settings.cli_models_for(provider).values()])
