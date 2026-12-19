from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from app.agent import (
    _decode_provider_conv_id,
    _encode_provider_conv_id,
    _run_amp_turn,
    _run_claude_turn,
    _run_codex_turn,
    _run_copilot_turn,
    _run_cursor_turn,
    _run_gemini_turn,
    _run_goose_turn,
    _run_opencode_turn,
)
from app.config import Settings


class _FakeStream:
    def __init__(self, lines: list[str]) -> None:
        self._lines = [f"{line}\n".encode("utf-8") for line in lines]
        self._idx = 0

    async def readline(self) -> bytes:
        if self._idx >= len(self._lines):
            return b""
        out = self._lines[self._idx]
        self._idx += 1
        return out

    async def read(self, n: int = -1) -> bytes:
        if self._idx >= len(self._lines):
            return b""
        if n and n > 0:
            out = self._lines[self._idx]
            self._idx += 1
            return out
        rest = b"".join(self._lines[self._idx :])
        self._idx = len(self._lines)
        return rest


class _FakeStdin:
    def __init__(self) -> None:
        self.written = bytearray()
        self.closed = False

    def write(self, data: bytes) -> None:
        self.written.extend(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class _FakeProcess:
    def __init__(self, stdout_lines: list[str], returncode: int = 0) -> None:
        self.stdin = _FakeStdin()
        self.stdout = _FakeStream(stdout_lines)
        self.stderr = _FakeStream([])
        self.returncode = returncode

    async def wait(self) -> int:
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9


def test_settings_active_cli_resolution():
    s_agy = Settings(_env_file=None, cli_provider="agy")
    assert s_agy.active_cli_bin() == "agy"
    assert s_agy.active_cli_models()["auto"] == "gemini-4-neon-medium"

    s_gemini = Settings(_env_file=None, cli_provider="gemini")
    assert s_gemini.active_cli_bin() == "gemini"
    assert s_gemini.active_cli_models()["fast"] == "gemini-2.5-flash"

    s_codex = Settings(_env_file=None, cli_provider="codex")
    assert s_codex.active_cli_bin() == "codex"
    assert s_codex.active_cli_models()["auto"] == ""

    s_claude = Settings(_env_file=None, cli_provider="claude")
    assert s_claude.active_cli_bin() == "claude"
    assert s_claude.active_cli_models()["deep"] == "opus"

    s_opencode = Settings(_env_file=None, cli_provider="opencode")
    assert s_opencode.active_cli_bin() == "opencode"
    assert s_opencode.active_cli_models()["auto"] == ""

    for prov, expected_bin in (
        ("cursor", "agent"),
        ("copilot", "copilot"),
        ("qwen", "qwen"),
        ("amp", "amp"),
        ("goose", "goose"),
    ):
        s = Settings(_env_file=None, cli_provider=prov)
        assert s.active_cli_bin() == expected_bin
        assert s.active_cli_models()["auto"] == ""


def test_provider_scoped_conversation_id():
    assert _encode_provider_conv_id("gemini", "sess-123") == "gemini:sess-123"
    assert _decode_provider_conv_id("gemini", "gemini:sess-123") == "sess-123"
    assert _decode_provider_conv_id("agy", "gemini:sess-123") == ""
    # Legacy unprefixed agy conversation IDs remain compatible with agy only
    assert _decode_provider_conv_id("agy", "legacy-uuid-1234") == "legacy-uuid-1234"
    assert _decode_provider_conv_id("gemini", "legacy-uuid-1234") == ""
    assert _decode_provider_conv_id("claude", "claude:abc") == "abc"
    assert _encode_provider_conv_id("opencode", "ses_123") == "opencode:ses_123"
    assert _decode_provider_conv_id("opencode", "opencode:ses_123") == "ses_123"
    assert _decode_provider_conv_id("agy", "opencode:ses_123") == ""


def test_gemini_turn_streaming():
    lines = [
        json.dumps({"type": "init", "session_id": "gem-1"}),
        json.dumps(
            {
                "type": "tool_use",
                "tool_name": "run_command",
                "parameters": {"CommandLine": "python scripts/poe2_tool.py tree-search"},
            }
        ),
        json.dumps({"type": "message", "role": "assistant", "content": "Hello "}),
        json.dumps({"type": "message", "role": "assistant", "content": "Exile!"}),
        json.dumps(
            {
                "type": "result",
                "status": "success",
                "session_id": "gem-1",
                "stats": {"input_tokens": 100, "output_tokens": 25},
            }
        ),
    ]
    fake_proc = _FakeProcess(lines)

    async def _collect():
        with patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=fake_proc)):
            return [
                ev
                async for ev in _run_gemini_turn(
                    "gemini", "gemini-2.5-pro", "test prompt", 30, None
                )
            ]

    events = asyncio.run(_collect())
    tokens = [e["text"] for e in events if e["type"] == "token"]
    statuses = [e for e in events if e["type"] == "status"]
    results = [e for e in events if e["type"] == "_turn_result"]

    assert "".join(tokens) == "Hello Exile!"
    assert len(statuses) == 1
    assert results[0]["conversation_id"] == "gem-1"
    assert results[0]["usage"]["input_tokens"] == 100
    assert fake_proc.stdin.written.decode("utf-8") == "test prompt"


def test_codex_turn_streaming():
    lines = [
        json.dumps({"type": "thread.started", "thread_id": "th-9"}),
        json.dumps(
            {
                "type": "item.started",
                "item": {"type": "web_search", "query": "poe2 patch 1.0"},
            }
        ),
        json.dumps(
            {
                "type": "item.completed",
                "item": {"type": "agent_message", "text": "Lightning Arrow scales well."},
            }
        ),
        json.dumps(
            {
                "type": "turn.completed",
                "usage": {"input_tokens": 210, "output_tokens": 40, "cached_input_tokens": 50},
            }
        ),
    ]
    fake_proc = _FakeProcess(lines)

    async def _collect():
        with patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=fake_proc)):
            return [
                ev
                async for ev in _run_codex_turn("codex", "", "test codex", 30, None)
            ]

    events = asyncio.run(_collect())
    tokens = [e["text"] for e in events if e["type"] == "token"]
    results = [e for e in events if e["type"] == "_turn_result"]

    assert "".join(tokens) == "Lightning Arrow scales well."
    assert results[0]["usage"]["input_tokens"] == 210
    assert results[0]["usage"]["cache_read_tokens"] == 50


@pytest.mark.parametrize("end_event", ["turn.completed", "turn.failed", None])
def test_codex_final_message_after_progress(end_event):
    lines = [
        json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": text}})
        for text in ("Checking gear.", "Checking passives.", "Upgrade fire resistance.")
    ]
    if end_event:
        lines.append(json.dumps({"type": end_event}))

    async def _collect():
        return [ev async for ev in _run_codex_turn("codex", "", "test", 30)]

    with patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=_FakeProcess(lines))) as spawn:
        events = asyncio.run(_collect())

    tokens = [ev["text"] for ev in events if ev["type"] == "token"]
    if end_event == "turn.failed":
        assert not tokens
        assert events[-1]["type"] == "_turn_error"
    else:
        assert tokens == ["Upgrade fire resistance."]
        assert events[-1]["response"] == tokens[0]
    assert spawn.call_args.args == ("codex", "--search", "exec", "--json", "--skip-git-repo-check", "-")


def test_claude_turn_streaming():
    lines = [
        json.dumps({"type": "system", "subtype": "init", "session_id": "cl-42"}),
        json.dumps(
            {
                "type": "stream_event",
                "event": {
                    "type": "content_block_delta",
                    "delta": {"type": "text_delta", "text": "Use Tailwind "},
                },
            }
        ),
        json.dumps(
            {
                "type": "stream_event",
                "event": {
                    "type": "content_block_delta",
                    "delta": {"type": "text_delta", "text": "for speed."},
                },
            }
        ),
        json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "session_id": "cl-42",
                "result": "Use Tailwind for speed.",
                "usage": {"input_tokens": 300, "output_tokens": 15},
            }
        ),
    ]
    fake_proc = _FakeProcess(lines)

    async def _collect():
        with patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=fake_proc)):
            return [
                ev
                async for ev in _run_claude_turn("claude", "sonnet", "test claude", 30, None)
            ]

    events = asyncio.run(_collect())
    tokens = [e["text"] for e in events if e["type"] == "token"]
    results = [e for e in events if e["type"] == "_turn_result"]

    assert "".join(tokens) == "Use Tailwind for speed."
    assert results[0]["conversation_id"] == "cl-42"
    assert results[0]["usage"]["output_tokens"] == 15


def test_opencode_turn_streaming():
    lines = [
        json.dumps(
            {
                "type": "step_start",
                "sessionID": "ses_abc123",
                "part": {"type": "step-start", "sessionID": "ses_abc123"},
            }
        ),
        json.dumps(
            {
                "type": "tool_use",
                "sessionID": "ses_abc123",
                "part": {
                    "type": "tool",
                    "tool": "bash",
                    "state": {
                        "status": "completed",
                        "input": {"command": "python scripts/poe2_tool.py tree-path --start Ranger"},
                    },
                },
            }
        ),
        json.dumps(
            {
                "type": "step_finish",
                "sessionID": "ses_abc123",
                "part": {
                    "type": "step-finish",
                    "reason": "tool-calls",
                    "tokens": {
                        "input": 120,
                        "output": 30,
                        "cache": {"read": 40, "write": 0},
                    },
                },
            }
        ),
        json.dumps(
            {
                "type": "text",
                "sessionID": "ses_abc123",
                "part": {"type": "text", "text": "Acrobatics is 12 points away."},
            }
        ),
        json.dumps(
            {
                "type": "step_finish",
                "sessionID": "ses_abc123",
                "part": {
                    "type": "step-finish",
                    "reason": "stop",
                    "tokens": {
                        "input": 80,
                        "output": 20,
                        "cache": {"read": 60, "write": 0},
                    },
                },
            }
        ),
    ]
    fake_proc = _FakeProcess(lines)
    mock_exec = AsyncMock(return_value=fake_proc)

    async def _collect():
        with patch("asyncio.create_subprocess_exec", new=mock_exec):
            return [
                ev
                async for ev in _run_opencode_turn(
                    "opencode",
                    "google/gemini-2.5-pro",
                    "test opencode",
                    30,
                    "ses_prev",
                )
            ]

    events = asyncio.run(_collect())
    tokens = [e["text"] for e in events if e["type"] == "token"]
    statuses = [e for e in events if e["type"] == "status"]
    results = [e for e in events if e["type"] == "_turn_result"]

    assert "".join(tokens) == "Acrobatics is 12 points away."
    assert len(statuses) == 1
    assert "passive tree path" in statuses[0]["label"].lower()
    assert results[0]["conversation_id"] == "ses_abc123"
    assert results[0]["usage"]["input_tokens"] == 200
    assert results[0]["usage"]["output_tokens"] == 50
    assert results[0]["usage"]["cache_read_tokens"] == 100
    assert fake_proc.stdin.written.decode("utf-8") == "test opencode"

    called_args = mock_exec.call_args.args
    assert called_args[:4] == ("opencode", "run", "--format", "json")
    assert "--model" in called_args and "google/gemini-2.5-pro" in called_args
    assert "--session" in called_args and "ses_prev" in called_args
    assert "OPENCODE_PERMISSION" in mock_exec.call_args.kwargs["env"]


def test_opencode_turn_error_event():
    lines = [
        json.dumps(
            {
                "type": "error",
                "sessionID": "ses_err",
                "error": {
                    "name": "ProviderAPIError",
                    "data": {"message": "Model not configured"},
                },
            }
        )
    ]
    fake_proc = _FakeProcess(lines, returncode=1)

    async def _collect():
        with patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=fake_proc)):
            return [
                ev
                async for ev in _run_opencode_turn("opencode", "", "test err", 30, None)
            ]

    events = asyncio.run(_collect())
    errors = [e for e in events if e["type"] == "_turn_error"]
    assert len(errors) == 1
    assert "Model not configured" in errors[0]["message"]


def test_cursor_turn_streaming():
    lines = [
        json.dumps({"type": "system", "subtype": "init", "session_id": "cur-99"}),
        json.dumps(
            {
                "type": "assistant",
                "timestamp_ms": 1700000001,
                "message": {"role": "assistant", "content": [{"type": "text", "text": "Use "}]},
            }
        ),
        json.dumps(
            {
                "type": "assistant",
                "timestamp_ms": 1700000002,
                "message": {"role": "assistant", "content": [{"type": "text", "text": "Acrobatics."}]},
            }
        ),
        json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "session_id": "cur-99",
                "result": "Use Acrobatics.",
                "usage": {"input_tokens": 50, "output_tokens": 10},
            }
        ),
    ]
    fake_proc = _FakeProcess(lines)

    async def _collect():
        with patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=fake_proc)):
            return [
                ev
                async for ev in _run_cursor_turn("agent", "", "test cursor", 30, None)
            ]

    events = asyncio.run(_collect())
    tokens = [e["text"] for e in events if e["type"] == "token"]
    results = [e for e in events if e["type"] == "_turn_result"]
    assert "".join(tokens) == "Use Acrobatics."
    assert results[0]["conversation_id"] == "cur-99"


def test_copilot_amp_goose_turn_streaming():
    # Copilot plain-text stream
    cop_proc = _FakeProcess(["Hello from Copilot"])

    async def _collect_cop():
        with patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=cop_proc)):
            return [ev async for ev in _run_copilot_turn("copilot", "", "hi", 30, None)]

    cop_events = asyncio.run(_collect_cop())
    assert "Hello from Copilot" in "".join(e["text"] for e in cop_events if e["type"] == "token")

    # Amp JSONL stream
    amp_lines = [
        json.dumps(
            {
                "type": "assistant",
                "message": {"content": [{"type": "text", "text": "Amp response."}]},
            }
        ),
        json.dumps({"type": "result", "is_error": False, "result": "Amp response."}),
    ]
    amp_proc = _FakeProcess(amp_lines)

    async def _collect_amp():
        with patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=amp_proc)):
            return [ev async for ev in _run_amp_turn("amp", "", "hi", 30, None)]

    amp_events = asyncio.run(_collect_amp())
    assert "".join(e["text"] for e in amp_events if e["type"] == "token") == "Amp response."

    # Goose JSONL stream
    goose_lines = [
        json.dumps(
            {
                "type": "message",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Goose response."}],
                },
            }
        )
    ]
    goose_proc = _FakeProcess(goose_lines)

    async def _collect_goose():
        with patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=goose_proc)):
            return [ev async for ev in _run_goose_turn("goose", "", "hi", 30, None)]

    goose_events = asyncio.run(_collect_goose())
    assert "".join(e["text"] for e in goose_events if e["type"] == "token") == "Goose response."


def test_claude_text_around_a_tool_call_is_not_glued_together():
    def stream(event: dict) -> str:
        return json.dumps({"type": "stream_event", "event": event})

    def text(value: str) -> list[str]:
        return [
            stream({"type": "content_block_start", "content_block": {"type": "text"}}),
            stream({"type": "content_block_delta", "delta": {"type": "text_delta", "text": value}}),
        ]

    lines = [*text("First."), stream({"type": "content_block_start", "content_block": {"type": "tool_use"}}), *text("Second.")]
    lines.append(json.dumps({"type": "result", "subtype": "success", "session_id": "c", "result": "Second."}))

    async def _collect():
        with patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=_FakeProcess(lines))):
            return [ev async for ev in _run_claude_turn("claude", "sonnet", "q", 30, None)]

    tokens = [e["text"] for e in asyncio.run(_collect()) if e["type"] == "token"]
    assert "".join(tokens) == "First.\n\nSecond."


def test_claude_turn_reports_a_summarized_conversation():
    lines = [
        json.dumps({"type": "system", "subtype": "compact_boundary", "session_id": "c"}),
        json.dumps({"type": "result", "subtype": "success", "session_id": "c", "result": "Ok."}),
    ]

    async def _collect():
        with patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=_FakeProcess(lines))):
            return [ev["type"] async for ev in _run_claude_turn("claude", "sonnet", "q", 30, "c")]

    assert asyncio.run(_collect()) == ["_compacted", "_turn_result"]
