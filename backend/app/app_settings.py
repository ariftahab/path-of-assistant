"""Choices the user makes in the app's Settings dialog, saved between runs.

Kept in ``backend/data/app_settings.json`` rather than in memory because the tools that read
them (``scripts/poe2_tool.py``, ``mcp_server.py``) run as separate processes.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Literal, get_args

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator

from app.cli_api_keys import API_KEYS_KEY, api_key_status, checked_api_key, saved_api_keys
from app.cli_models import forget_account_models
from app.cli_path import find_cli
from app.config import CliProvider, get_settings
from app.tools import trade_price

router = APIRouter()

PRICE_CHECK_RISK_NOTE = (
    "Runs your trade search and reads the cheapest listings through the trade site's undocumented "
    "API (api/trade2). Grinding Gear Games' developer rules say endpoints outside their documented "
    "API must not be used, and they do not approve third-party tools. The requests carry no login "
    "and stay far below the rate limit, and no account action over a price check is documented, "
    "but the risk is yours: at minimum a temporary trade-site block for your IP if a limit is hit."
)


OPEN_IN_APP_WINDOW_KEY = "open_in_app_window"
SELECTED_MODELS_KEY = "selected_models"
UI_LANGUAGE_KEY = "ui_language"
OLLAMA_VISION_KEY = "ollama_vision_enabled"
OLLAMA_NUM_CTX_KEY = "ollama_num_ctx"
MIN_NUM_CTX = 2048
MAX_NUM_CTX = 1_048_576

UiLanguage = Literal["en", "tr", "de", "fr", "es", "pt", "ru", "ja", "ko", "zh-TW"]

CLI_LABELS = {
    "agy": "Antigravity (agy)",
    "codex": "Codex CLI",
    "claude": "Claude Code",
    "opencode": "OpenCode",
    "cursor": "Cursor Agent",
    "copilot": "GitHub Copilot CLI",
    "qwen": "Qwen Code",
    "amp": "Amp",
    "goose": "Goose",
    "ollama": "Ollama / OpenAI-compatible",
}
_MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+\[\]-]{0,119}")


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_setting(key: str, value: Any, path: Path | None = None) -> None:
    """Merge one value into the settings file (atomic replace, so a reader never sees half a file)."""
    path = path or trade_price.SETTINGS_FILE
    data = _read(path)
    data[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.chmod(0o600)  # the file can hold an API key
    os.replace(tmp, path)


def _saved_models(saved: dict[str, Any]) -> dict[str, str]:
    """The model picked for each CLI. v1.7 could only save agy's, under its own key."""
    models = {"agy": saved.get("agy_selected_model")}
    if isinstance(saved.get(SELECTED_MODELS_KEY), dict):
        models.update(saved[SELECTED_MODELS_KEY])
    return {
        cli: model
        for cli, model in models.items()
        if cli in get_args(CliProvider) and isinstance(model, str) and _MODEL_RE.fullmatch(model)
    }


def apply_saved_cli_choices() -> None:
    """Put the saved CLI choices over the ones from ``.env``, in the settings every chat turn reads."""
    saved = _read(trade_price.SETTINGS_FILE)
    settings = get_settings()
    provider = saved.get("cli_provider")
    if provider in get_args(CliProvider):
        settings.cli_provider = provider
    fallback = saved.get("cli_fallback_provider")
    if fallback == "" or fallback in get_args(CliProvider):
        settings.cli_fallback_provider = fallback
    settings.selected_models = _saved_models(saved)
    vision = saved.get(OLLAMA_VISION_KEY)
    if isinstance(vision, bool):
        settings.ollama_vision_enabled = vision
    num_ctx = saved.get(OLLAMA_NUM_CTX_KEY)
    if isinstance(num_ctx, int) and not isinstance(num_ctx, bool) and MIN_NUM_CTX <= num_ctx <= MAX_NUM_CTX:
        settings.ollama_num_ctx = num_ctx


def _cli_installed(provider: str) -> bool:
    if provider == "ollama":
        return True
    return bool(find_cli(get_settings().cli_bin_for(provider)))


def _cli_changes(patch: SettingsPatch) -> dict[str, Any]:
    """Check the requested CLI choices and return the values to save."""
    settings = get_settings()
    changes: dict[str, Any] = {}
    if patch.cli_provider is not None and patch.cli_provider != settings.cli_provider:
        changes["cli_provider"] = patch.cli_provider
        # Choosing the current fallback as the main CLI swaps the two
        if patch.cli_fallback_provider is None and patch.cli_provider == settings.fallback_cli_provider():
            old = settings.cli_provider
            changes["cli_fallback_provider"] = old if _cli_installed(old) else ""
    if patch.cli_fallback_provider is not None:
        changes["cli_fallback_provider"] = patch.cli_fallback_provider
    if patch.cli_model is not None:
        saved = _saved_models(_read(trade_price.SETTINGS_FILE))
        # An empty value is kept: it also switches off the agy model a v1.7 file may still hold
        changes[SELECTED_MODELS_KEY] = {**saved, patch.cli_model.cli: patch.cli_model.model}

    for key in ("cli_provider", "cli_fallback_provider"):
        chosen = changes.get(key)
        if chosen and not _cli_installed(chosen):
            raise HTTPException(status_code=409, detail=f"{CLI_LABELS[chosen]} is not installed on this computer.")
    if changes.get("cli_fallback_provider") == changes.get("cli_provider", settings.cli_provider):
        raise HTTPException(status_code=409, detail="The fallback CLI must differ from the main one.")
    return changes


def ui_language() -> str:
    """The language chosen for the app's interface."""
    saved = _read(trade_price.SETTINGS_FILE).get(UI_LANGUAGE_KEY)
    return saved if saved in get_args(UiLanguage) else "en"


def current_settings() -> dict[str, Any]:
    status = trade_price.price_check_status()
    saved = _read(trade_price.SETTINGS_FILE)
    open_in_app_window = saved.get(OPEN_IN_APP_WINDOW_KEY)
    settings = get_settings()
    return {
        "trade_price_check": {
            "enabled": status["enabled"],
            # "environment" means the process was started with TRADE_PRICE_CHECK_ENABLED set:
            # that wins over the saved choice, so the switch cannot change it.
            "source": status["source"],
            "locked": status["source"] == "environment",
            "risk_note": PRICE_CHECK_RISK_NOTE,
        },
        "cli": {
            "provider": settings.cli_provider,
            "fallback": settings.fallback_cli_provider() or "",
            "models": settings.selected_models,
            "options": [
                {"id": cli, "label": CLI_LABELS[cli], "installed": _cli_installed(cli)}
                for cli in get_args(CliProvider)
            ],
        },
        "api_keys": api_key_status(),
        "openai_endpoint": {
            "vision_enabled": bool(settings.ollama_vision_enabled),
            "num_ctx": int(settings.ollama_num_ctx),
        },
        "open_in_app_window": open_in_app_window if isinstance(open_in_app_window, bool) else True,
        "ui_language": ui_language(),
    }


class CliModelChoice(BaseModel):
    cli: CliProvider
    model: str  # "" = choose automatically

    @field_validator("model")
    @classmethod
    def _valid_model(cls, value: str) -> str:
        value = value.strip()
        # Passed to the CLI as an argument, so it must not look like a flag
        if value and not _MODEL_RE.fullmatch(value):
            raise ValueError("Invalid model name.")
        return value


class ApiKeyPatch(BaseModel):
    cli: CliProvider
    key: str | None = None  # None = keep the saved one, "" = remove it
    base_url: str = ""  # "" = the usual one


class SettingsPatch(BaseModel):
    trade_price_check_enabled: bool | None = None
    open_in_app_window: bool | None = None
    ui_language: UiLanguage | None = None
    cli_provider: CliProvider | None = None
    cli_fallback_provider: CliProvider | Literal[""] | None = None  # "" = no fallback
    cli_model: CliModelChoice | None = None
    api_key: ApiKeyPatch | None = None
    ollama_vision_enabled: bool | None = None
    ollama_num_ctx: int | None = None

    @field_validator("ollama_num_ctx")
    @classmethod
    def _valid_num_ctx(cls, value: int | None) -> int | None:
        if value is not None and not (MIN_NUM_CTX <= value <= MAX_NUM_CTX):
            raise ValueError(f"Max context window must be between {MIN_NUM_CTX} and {MAX_NUM_CTX}.")
        return value


@router.get("/api/settings")
async def get_settings_endpoint() -> dict[str, Any]:
    return current_settings()


@router.put("/api/settings")
async def update_settings_endpoint(patch: SettingsPatch) -> dict[str, Any]:
    if patch.trade_price_check_enabled is not None:
        if trade_price.price_check_status()["source"] == "environment":
            raise HTTPException(
                status_code=409,
                detail=(
                    f"The live price check is fixed by the {trade_price.ENABLE_ENV} environment "
                    "variable this app was started with. Remove it to use this switch."
                ),
            )
        try:
            save_setting(trade_price.SETTING_KEY, patch.trade_price_check_enabled)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Could not save the setting: {exc}")
    if patch.open_in_app_window is not None:
        try:
            save_setting(OPEN_IN_APP_WINDOW_KEY, patch.open_in_app_window)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Could not save the setting: {exc}")
    if patch.ui_language is not None:
        try:
            save_setting(UI_LANGUAGE_KEY, patch.ui_language)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Could not save the setting: {exc}")
    if patch.api_key is not None:
        cli = patch.api_key.cli
        try:
            value = checked_api_key(cli, patch.api_key.key, patch.api_key.base_url)
            others = {name: api for name, api in saved_api_keys().items() if name != cli}
            save_setting(API_KEYS_KEY, {**others, cli: value} if value else others)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Could not save the setting: {exc}")
        from app.agent import forget_quota_cooldowns  # agent imports this module

        # The key has its own quota and models
        forget_quota_cooldowns(cli)
        forget_account_models(cli)
    if patch.ollama_vision_enabled is not None:
        try:
            save_setting(OLLAMA_VISION_KEY, patch.ollama_vision_enabled)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Could not save the setting: {exc}")
        finally:
            apply_saved_cli_choices()
    if patch.ollama_num_ctx is not None:
        try:
            save_setting(OLLAMA_NUM_CTX_KEY, patch.ollama_num_ctx)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Could not save the setting: {exc}")
        finally:
            apply_saved_cli_choices()
    cli_changes = _cli_changes(patch)
    if cli_changes:
        try:
            for key, value in cli_changes.items():
                save_setting(key, value)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Could not save the setting: {exc}")
        finally:
            apply_saved_cli_choices()
    return current_settings()
