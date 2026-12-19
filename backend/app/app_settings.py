"""Choices the user makes in the app's Settings dialog, saved between runs.

Kept in ``backend/data/app_settings.json`` rather than in memory because the tools that read
them (``scripts/poe2_tool.py``, ``mcp_server.py``) run as separate processes.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Any, Literal, get_args

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator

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

CLI_LABELS = {
    "agy": "Antigravity (agy)",
    "gemini": "Gemini CLI",
    "codex": "Codex CLI",
    "claude": "Claude Code",
    "opencode": "OpenCode",
    "cursor": "Cursor Agent",
    "copilot": "GitHub Copilot CLI",
    "qwen": "Qwen Code",
    "amp": "Amp",
    "goose": "Goose",
}
_MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}")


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
    os.replace(tmp, path)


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
    model = saved.get("agy_selected_model")
    if isinstance(model, str) and (not model or _MODEL_RE.fullmatch(model)):
        settings.agy_selected_model = model


def _cli_installed(provider: str) -> bool:
    return bool(shutil.which(get_settings().cli_bin_for(provider)))


def _cli_changes(patch: SettingsPatch) -> dict[str, str]:
    """Check the requested CLI choices and return the values to save."""
    settings = get_settings()
    changes: dict[str, str] = {}
    if patch.cli_provider is not None and patch.cli_provider != settings.cli_provider:
        changes["cli_provider"] = patch.cli_provider
        # Choosing the current fallback as the main CLI swaps the two
        if patch.cli_fallback_provider is None and patch.cli_provider == settings.fallback_cli_provider():
            old = settings.cli_provider
            changes["cli_fallback_provider"] = old if _cli_installed(old) else ""
    if patch.cli_fallback_provider is not None:
        changes["cli_fallback_provider"] = patch.cli_fallback_provider
    if patch.agy_selected_model is not None:
        changes["agy_selected_model"] = patch.agy_selected_model

    for key in ("cli_provider", "cli_fallback_provider"):
        chosen = changes.get(key)
        if chosen and not _cli_installed(chosen):
            raise HTTPException(status_code=409, detail=f"{CLI_LABELS[chosen]} is not installed on this computer.")
    if changes.get("cli_fallback_provider") == changes.get("cli_provider", settings.cli_provider):
        raise HTTPException(status_code=409, detail="The fallback CLI must differ from the main one.")
    return changes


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
            "agy_model": settings.agy_selected_model,
            "options": [
                {"id": cli, "label": CLI_LABELS[cli], "installed": _cli_installed(cli)}
                for cli in get_args(CliProvider)
            ],
        },
        "open_in_app_window": open_in_app_window if isinstance(open_in_app_window, bool) else True,
    }


class SettingsPatch(BaseModel):
    trade_price_check_enabled: bool | None = None
    open_in_app_window: bool | None = None
    cli_provider: CliProvider | None = None
    cli_fallback_provider: CliProvider | Literal[""] | None = None  # "" = no fallback
    agy_selected_model: str | None = None  # "" = choose automatically

    @field_validator("agy_selected_model")
    @classmethod
    def _valid_model(cls, value: str | None) -> str | None:
        value = value.strip() if value else value
        # Passed to the CLI as an argument, so it must not look like a flag
        if value and not _MODEL_RE.fullmatch(value):
            raise ValueError("Invalid model name.")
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
