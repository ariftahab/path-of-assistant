"""Chat tool: tell the running Path of Assistant server that the player equipped the compared item.

The chat agent runs as an external CLI, so it reaches the session build through the local server
(``POST /api/overlay/equip-last-compared``). All safety rules live in that endpoint; this client
only talks to a loopback address and turns every failure into a message the agent can relay.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

DEFAULT_PORT = 8765
REQUEST_TIMEOUT_S = 120.0
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def default_api_base() -> str:
    explicit = os.environ.get("POA_API_URL", "").strip()
    if explicit:
        return explicit
    port = os.environ.get("PORT", "").strip()
    return f"http://127.0.0.1:{port if port.isdigit() else DEFAULT_PORT}"


def _refusal(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": code, "message": message}


def equip_last_compared(
    session_id: str, slot: str | None = None, api_base: str | None = None
) -> dict[str, Any]:
    """Equip the item of the last overlay comparison into ``session_id``'s build.

    Returns the server's answer: ``{"ok": true, "item", "slot_label", "replaced", ...}`` or
    ``{"ok": false, "error", "message"}`` (nothing changed).
    """
    session_id = (session_id or "").strip()
    if not session_id:
        return _refusal("no_session", "Nothing was equipped: no session id was given to the tool.")
    base = (api_base or default_api_base()).rstrip("/")
    parts = urlsplit(base)
    if parts.scheme != "http" or (parts.hostname or "") not in _LOOPBACK_HOSTS:
        return _refusal(
            "bad_api_address",
            "Nothing was equipped: the tool only talks to the Path of Assistant server on this PC (127.0.0.1).",
        )
    body = json.dumps({"session_id": session_id, "slot": (slot or None)}).encode("utf-8")
    request = urllib.request.Request(
        f"{base}/api/overlay/equip-last-compared",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_S) as response:  # noqa: S310 - loopback only
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = str(json.loads(exc.read().decode("utf-8")).get("detail") or "")
        except Exception:  # noqa: BLE001
            pass
        return _refusal(
            "server_error",
            f"Nothing was equipped: the Path of Assistant server answered HTTP {exc.code}"
            + (f" ({detail})" if detail else "")
            + ".",
        )
    except (urllib.error.URLError, OSError, ValueError):
        return _refusal(
            "backend_unreachable",
            f"Nothing was equipped: the Path of Assistant server could not be reached at {base}. "
            "The user can press Equipped on the overlay card instead.",
        )
    if not isinstance(payload, dict) or "ok" not in payload:
        return _refusal("unexpected_response", "Nothing was equipped: the server sent an unexpected answer.")
    return payload
