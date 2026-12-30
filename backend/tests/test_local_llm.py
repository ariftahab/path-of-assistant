"""Tests for the built-in Ollama / OpenAI-compatible HTTP provider and its tools."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app import agent, app_settings, local_llm, local_llm_tools
from app.config import Settings
from app.tools import trade_price


@pytest.fixture(autouse=True)
def _english_app(monkeypatch):
    """The notes under an answer follow the app's language: not the one saved on this PC."""
    monkeypatch.setattr(agent, "ui_language", lambda: "en")


class _FakeStreamResponse:
    def __init__(self, status_code: int, lines: list[str], body: bytes = b"") -> None:
        self.status_code = status_code
        self._lines = lines
        self._body = body

    async def __aenter__(self) -> _FakeStreamResponse:
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        return None

    async def aread(self) -> bytes:
        return self._body

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class _FakeAsyncClient:
    """Drop-in replacement for httpx.AsyncClient that replays scripted responses."""

    def __init__(self, responses: list[_FakeStreamResponse], recorded: list[dict[str, Any]], headers=None, **_kw) -> None:
        self._responses = list(responses)
        self._recorded = recorded
        self._headers = dict(headers or {})

    async def __aenter__(self) -> _FakeAsyncClient:
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        return None

    def stream(self, method: str, url: str, json: Any = None):
        self._recorded.append({"method": method, "url": url, "json": json, "headers": self._headers})
        return self._responses.pop(0)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", "http://127.0.0.1:11434/v1"),
        ("http://127.0.0.1:11434", "http://127.0.0.1:11434/v1"),
        ("http://127.0.0.1:11434/v1/", "http://127.0.0.1:11434/v1"),
        ("http://127.0.0.1:11434/v1/chat/completions", "http://127.0.0.1:11434/v1"),
        ("http://127.0.0.1:11434/api/chat", "http://127.0.0.1:11434/v1"),
        ("https://api.openai.com", "https://api.openai.com/v1"),
        ("https://openrouter.ai/api/v1/chat/completions", "https://openrouter.ai/api/v1"),
        ("http://127.0.0.1:1234/v1/models", "http://127.0.0.1:1234/v1"),
    ],
)
def test_normalize_base_url(raw: str, expected: str):
    assert local_llm.normalize_base_url(raw) == expected


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://127.0.0.1:11434/v1", True),
        ("http://localhost:11434", True),
        ("http://myhost/api", True),
        ("https://api.openai.com/v1", False),
        ("http://127.0.0.1:1234/v1", False),
    ],
)
def test_is_ollama_url(url: str, expected: bool):
    assert local_llm.is_ollama_url(url) is expected


def test_parse_models_payload_openai_and_ollama():
    openai = {"data": [{"id": "gpt-4o-mini"}, {"id": "qwen3:8b"}]}
    assert local_llm._parse_models_payload(openai) == [
        {"id": "gpt-4o-mini", "label": "gpt-4o-mini"},
        {"id": "qwen3:8b", "label": "qwen3:8b"},
    ]
    ollama = {"models": [{"name": "qwen3:8b"}, {"name": "qwen3:14b"}]}
    assert local_llm._parse_models_payload(ollama) == [
        {"id": "qwen3:8b", "label": "qwen3:8b"},
        {"id": "qwen3:14b", "label": "qwen3:14b"},
    ]


def test_tool_call_index_handles_null_and_omitted_indices():
    acc: dict[int, dict[str, Any]] = {}
    assert local_llm._tool_call_index({"index": None, "id": "a", "function": {"name": "t1"}}, acc) == 0
    acc[0] = {"id": "a", "type": "function", "function": {"name": "t1", "arguments": '{"q":1}'}}
    assert local_llm._tool_call_index({"index": None, "id": "b", "function": {"name": "t2"}}, acc) == 1
    assert local_llm._tool_call_index({"function": {"name": "t1", "arguments": '{"q":2}'}}, acc) == 1
    assert local_llm._tool_call_index({"index": 2}, acc) == 2


def test_extract_text_tool_calls():
    allowed = {"poe2_query_items", "poe2_search_gems"}
    fenced = '```json\n{"name": "poe2_query_items", "arguments": {"name": "Headhunter"}}\n```'
    calls = local_llm._extract_text_tool_calls(fenced, allowed)
    assert len(calls) == 1
    assert calls[0]["function"]["name"] == "poe2_query_items"
    assert json.loads(calls[0]["function"]["arguments"]) == {"name": "Headhunter"}

    assert local_llm._extract_text_tool_calls("Here is some normal prose.", allowed) == []
    assert local_llm._extract_text_tool_calls('{"name": "unknown_tool", "arguments": {}}', allowed) == []


def test_config_defaults_use_qwen3_and_num_ctx():
    s = Settings(_env_file=None, cli_provider="ollama")
    assert s.ollama_base_url == "http://127.0.0.1:11434/v1"
    assert s.ollama_fast_model == "qwen3:4b"
    assert s.ollama_auto_model == "qwen3:8b"
    assert s.ollama_deep_model == "qwen3:14b"
    assert s.ollama_num_ctx == 32768
    assert s.active_cli_bin() == ""
    assert s.active_cli_models() == {"fast": "qwen3:4b", "auto": "qwen3:8b", "deep": "qwen3:14b"}


def test_local_prompt_requires_search_first_and_uses_today_line(monkeypatch):
    monkeypatch.setattr(agent, "_today_line", lambda: "Today is 2026-12-28. The current trade league is Standard.")
    prompt = agent._build_system_prompt("wiki_only", "ollama")
    lower = prompt.lower()
    assert "never guess" in lower
    assert "search first" in lower
    assert "item" in lower and "gem" in lower and "passive" in lower
    assert "Today is 2026-12-28. The current trade league is Standard." in prompt


def test_openai_compatible_tool_loop_and_auth_header(monkeypatch):
    recorded: list[dict[str, Any]] = []
    responses = [
        _FakeStreamResponse(
            200,
            [
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","function":{"name":"poe2_query_items","arguments":"{\\"name\\":"}}]}}]}',
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":" \\"Headhunter\\"}"}}]}}]}',
                "data: [DONE]",
            ],
        ),
        _FakeStreamResponse(
            200,
            [
                'data: {"choices":[{"delta":{"content":"Found Headhunter."}}]}',
                'data: {"usage":{"prompt_tokens":50,"completion_tokens":10}}',
                "data: [DONE]",
            ],
        ),
    ]

    monkeypatch.setattr(local_llm.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(responses, recorded, **kw))
    monkeypatch.setattr(
        local_llm,
        "dispatch_local_tool",
        AsyncMock(return_value={"items": [{"name": "Headhunter"}]}),
    )

    async def _run():
        return [
            ev
            async for ev in local_llm.run_ollama_turn(
                "https://api.example.com/v1",
                model="gpt-4o-mini",
                prompt="Tell me about Headhunter",
                api_key="sk-test-1234",
                use_native_ollama=False,
            )
        ]

    events = asyncio.run(_run())
    assert recorded[0]["url"] == "https://api.example.com/v1/chat/completions"
    assert recorded[0]["headers"]["Authorization"] == "Bearer sk-test-1234"
    assert "".join(e["text"] for e in events if e["type"] == "token") == "Found Headhunter."
    result = [e for e in events if e["type"] == "_turn_result"][0]
    assert result["usage"]["input_tokens"] == 50
    assert result["usage"]["output_tokens"] == 10
    assert result["tool_calls"] == [{"name": "poe2_query_items", "args": {"name": "Headhunter"}, "ok": True}]


def test_native_ollama_sets_num_ctx_and_handles_tool_calls(monkeypatch):
    recorded: list[dict[str, Any]] = []
    responses = [
        _FakeStreamResponse(
            200,
            [
                json.dumps(
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {"function": {"name": "poe2_search_gems", "arguments": {"name": "Spark"}}}
                            ],
                        },
                        "done": False,
                    }
                ),
                json.dumps({"message": {"role": "assistant", "content": ""}, "done": True}),
            ],
        ),
        _FakeStreamResponse(
            200,
            [
                json.dumps({"message": {"role": "assistant", "content": "Spark fires projectiles."}, "done": False}),
                json.dumps({"done": True, "prompt_eval_count": 40, "eval_count": 12}),
            ],
        ),
    ]

    monkeypatch.setattr(local_llm.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(responses, recorded, **kw))
    monkeypatch.setattr(
        local_llm,
        "dispatch_local_tool",
        AsyncMock(return_value={"gems": [{"name": "Spark"}]}),
    )

    async def _run():
        return [
            ev
            async for ev in local_llm.run_ollama_turn(
                "http://127.0.0.1:11434/v1",
                model="qwen3:8b",
                prompt="How does Spark work?",
                num_ctx=32768,
                use_native_ollama=True,
            )
        ]

    events = asyncio.run(_run())
    assert recorded[0]["url"] == "http://127.0.0.1:11434/api/chat"
    assert recorded[0]["json"]["options"]["num_ctx"] == 32768
    result = [e for e in events if e["type"] == "_turn_result"][0]
    assert result["response"] == "Spark fires projectiles."
    assert result["usage"]["input_tokens"] == 40
    assert result["usage"]["output_tokens"] == 12
    assert result["tool_calls"][0]["ok"] is True


def test_duplicate_tool_call_stops_loop(monkeypatch):
    recorded: list[dict[str, Any]] = []
    call_chunk = json.dumps(
        {
            "message": {
                "role": "assistant",
                "tool_calls": [{"function": {"name": "poe2_search_gems", "arguments": {"name": "Spark"}}}],
            },
            "done": True,
        }
    )
    responses = [
        _FakeStreamResponse(200, [call_chunk]),
        _FakeStreamResponse(200, [call_chunk]),
        _FakeStreamResponse(200, [json.dumps({"message": {"content": "Final answer."}, "done": True})]),
    ]
    mock_tool = AsyncMock(return_value={"gems": [{"name": "Spark"}]})
    monkeypatch.setattr(local_llm.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(responses, recorded, **kw))
    monkeypatch.setattr(local_llm, "dispatch_local_tool", mock_tool)

    async def _run():
        return [
            ev
            async for ev in local_llm.run_ollama_turn(
                "http://127.0.0.1:11434/v1",
                model="qwen3:8b",
                prompt="Spark?",
                use_native_ollama=True,
            )
        ]

    events = asyncio.run(_run())
    assert mock_tool.call_count == 1
    assert "".join(e["text"] for e in events if e["type"] == "token") == "Final answer."


def test_tools_unsupported_falls_back_gracefully(monkeypatch):
    recorded: list[dict[str, Any]] = []
    responses = [
        _FakeStreamResponse(400, [], body=b'{"error":"Model does not support tools"}'),
        _FakeStreamResponse(200, ['data: {"choices":[{"delta":{"content":"Fallback answer."}}]}', "data: [DONE]"]),
    ]
    monkeypatch.setattr(local_llm.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(responses, recorded, **kw))

    async def _run():
        return [
            ev
            async for ev in local_llm.run_ollama_turn(
                "http://127.0.0.1:1234/v1",
                model="tiny-model",
                prompt="Hi",
                use_native_ollama=False,
            )
        ]

    events = asyncio.run(_run())
    assert "tools" in recorded[0]["json"]
    assert "tools" not in recorded[1]["json"]
    assert "".join(e["text"] for e in events if e["type"] == "token") == "Fallback answer."


def test_no_lookup_note_added_only_when_no_successful_tool_call(monkeypatch):
    settings = Settings(_env_file=None, cli_provider="ollama")
    monkeypatch.setattr(agent, "get_settings", lambda: settings)
    monkeypatch.setattr(app_settings, "get_settings", lambda: settings)
    monkeypatch.setattr(trade_price, "price_check_enabled", lambda: False)

    async def _run_with_records(records: list[dict[str, Any]]):
        async def _fake_turn(*_a, **_kw):
            yield {"type": "token", "text": "Here is my answer."}
            yield {
                "type": "_turn_result",
                "conversation_id": "",
                "response": "Here is my answer.",
                "usage": {},
                "streamed_any_delta": True,
                "tool_calls": records,
            }

        with patch.object(agent, "_run_ollama_provider_turn", _fake_turn):
            events = [
                ev
                async for ev in agent.stream_poe2_chat(
                    [{"role": "user", "content": "What item should I use?"}],
                    session_id=None,
                )
            ]
        return "".join(e["text"] for e in events if e["type"] == "token")

    no_tools = asyncio.run(_run_with_records([]))
    assert "not looked up" in no_tools.lower()

    failed_tool = asyncio.run(_run_with_records([{"name": "poe2_query_items", "args": {}, "ok": False}]))
    assert "not looked up" in failed_tool.lower()

    ok_tool = asyncio.run(_run_with_records([{"name": "poe2_query_items", "args": {}, "ok": True}]))
    assert "not looked up" not in ok_tool.lower()


def test_local_tools_match_main_and_respect_price_check_toggle():
    names_off = {t["function"]["name"] for t in local_llm_tools.get_local_llm_tools(include_price_check=False)}
    names_on = {t["function"]["name"] for t in local_llm_tools.get_local_llm_tools(include_price_check=True)}
    assert "poe2_trade_price" not in names_off
    assert "poe2_trade_price" in names_on
    # Ensure fork-only tools that do not exist on main are NOT exposed
    assert "poe2_pob_try" not in names_on
    assert "poe2_pob_upgrades" not in names_on
    assert "poe2_support_gems" in names_on
    assert "poe2_try_item" in names_on
    assert "poe2_try_skill" in names_on
    assert "poe2_spirit_skills" in names_on
    assert "poe2_runes" in names_on
    assert "poe2_build_check" in names_on
    assert "poe2_slot_mods" in names_on

    assert local_llm_tools.is_successful_tool_result({"ok": True}) is True
    assert local_llm_tools.is_successful_tool_result({"items": []}) is True
    assert local_llm_tools.is_successful_tool_result({"ok": False}) is False
    assert local_llm_tools.is_successful_tool_result({"error": "not_found"}) is False


def test_compact_json_always_valid():
    big = {"data": "x" * (local_llm_tools.MAX_TOOL_RESULT_CHARS + 5000)}
    out = local_llm_tools.compact_json(big)
    assert len(out) <= local_llm_tools.MAX_TOOL_RESULT_CHARS
    parsed = json.loads(out)
    assert "shortened" in parsed


def test_plan_cli_attempts_includes_ollama_without_binary(monkeypatch):
    s = Settings(_env_file=None, cli_provider="ollama")
    monkeypatch.setattr(agent, "get_settings", lambda: s)
    monkeypatch.setattr(agent.shutil, "which", lambda _name: None)
    attempts, notes = agent._plan_cli_attempts("hello", "auto", "wiki_only")
    assert len(attempts) == 1
    assert attempts[0]["provider"] == "ollama"
    assert attempts[0]["model"] == "qwen3:8b"
    assert notes == []


def test_vision_message_encoding(tmp_path):
    img = tmp_path / "shot.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    plain = local_llm._user_message("check this", [str(img)], vision_enabled=False, native_ollama=False)
    assert plain == {"role": "user", "content": "check this"}

    openai_msg = local_llm._user_message("check this", [str(img)], vision_enabled=True, native_ollama=False)
    assert isinstance(openai_msg["content"], list)
    assert openai_msg["content"][0] == {"type": "text", "text": "check this"}
    assert openai_msg["content"][1]["type"] == "image_url"
    assert openai_msg["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")

    ollama_msg = local_llm._user_message("check this", [str(img)], vision_enabled=True, native_ollama=True)
    assert ollama_msg["content"] == "check this"
    assert isinstance(ollama_msg["images"], list) and len(ollama_msg["images"]) == 1


def test_context_near_max_warning_uses_last_round_not_sum(monkeypatch):
    settings = Settings(_env_file=None, cli_provider="ollama", ollama_num_ctx=10000)
    monkeypatch.setattr(agent, "get_settings", lambda: settings)
    monkeypatch.setattr(app_settings, "get_settings", lambda: settings)
    monkeypatch.setattr(trade_price, "price_check_enabled", lambda: False)

    async def _run_with_usage(usage: dict[str, int]) -> str:
        async def _fake_turn(*_a, **_kw):
            yield {"type": "token", "text": "Answer."}
            yield {
                "type": "_turn_result",
                "conversation_id": "",
                "response": "Answer.",
                "usage": usage,
                "streamed_any_delta": True,
                "tool_calls": [{"name": "poe2_tree_search", "args": {}, "ok": True}],
            }

        with patch.object(agent, "_run_ollama_provider_turn", _fake_turn):
            events = [
                ev
                async for ev in agent.stream_poe2_chat(
                    [{"role": "user", "content": "Check my tree"}],
                    session_id=None,
                )
            ]
        return "".join(e["text"] for e in events if e["type"] == "token")

    # 5 rounds of 3k = 15k total, but last round is only 3k -> must NOT warn
    sum_only = asyncio.run(_run_with_usage({"input_tokens": 15000, "last_input_tokens": 3000, "output_tokens": 20}))
    assert "new chat" not in sum_only.lower()

    # Last round is 8.5k out of 10k -> MUST warn with last round count
    high = asyncio.run(_run_with_usage({"input_tokens": 20000, "last_input_tokens": 8500, "output_tokens": 20}))
    assert "new chat" in high.lower()
    assert "8,500 / 10,000" in high
    assert "85%" in high


def test_ollama_respec_block_has_no_shell_command():
    block = agent._format_ollama_respec_tool_block("abc123")
    assert "poe2_passive_respec" in block
    assert "abc123" in block
    assert "scripts/poe2_tool.py" not in block


def test_openai_endpoint_settings_persist_and_validate(monkeypatch, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setattr(trade_price, "SETTINGS_FILE", tmp_path / "data" / "app_settings.json")
    s = Settings(_env_file=None, cli_provider="ollama")
    monkeypatch.setattr(app_settings, "get_settings", lambda: s)
    app = FastAPI()
    app.include_router(app_settings.router)
    client = TestClient(app)

    initial = client.get("/api/settings").json()["openai_endpoint"]
    assert initial == {"vision_enabled": False, "num_ctx": 32768}

    updated = client.put(
        "/api/settings",
        json={"ollama_vision_enabled": True, "ollama_num_ctx": 65536},
    ).json()["openai_endpoint"]
    assert updated == {"vision_enabled": True, "num_ctx": 65536}
    assert s.ollama_vision_enabled is True
    assert s.ollama_num_ctx == 65536

    # Reject out-of-range context window
    assert client.put("/api/settings", json={"ollama_num_ctx": 512}).status_code == 422


_PLAN = {"ok": True, "remove": [{"id": "1", "name": "N1"}], "add": [], "summary": "refund 1"}


def _build_turn(monkeypatch, tmp_path, script, *, text="hi", images=None, saved=None, compare_items=None, **config):
    """One chat turn with a loaded PoB2 build; ``script[provider]`` holds the events that provider sends."""
    from app.sessions import SessionStore

    settings = Settings(_env_file=None, **config)
    store = SessionStore(db_path=tmp_path / "sessions.db")
    build = {"title": "B", "url": "pob2-local://x", "pob_xml_path": str(tmp_path / f"{'a' * 40}.xml")}
    sid = store.create_session(loaded_build={**build, "variants": []})["id"]
    prompts: dict[str, str] = {}

    async def fake_turn(**kwargs):
        prompts[kwargs["provider"]] = kwargs["prompt"]
        for ev in script[kwargs["provider"]]:
            yield ev

    async def no_items(_paths):
        return ""

    async def run():
        return [e async for e in agent.stream_poe2_chat(
            history=[{"role": "user", "content": text}], session_id=sid, api_base_url="http://127.0.0.1:8793",
            loaded_build={**build, "items": []}, images=images, compare_items=compare_items,
        )]

    agent._quota_cooldowns.clear()
    monkeypatch.setattr(agent, "session_store", store)
    monkeypatch.setattr(agent, "get_settings", lambda: settings)
    monkeypatch.setattr(agent.shutil, "which", lambda b: f"/bin/{b}")
    monkeypatch.setattr(agent, "_run_cli_turn", fake_turn)
    monkeypatch.setattr(agent, "_screenshot_items", no_items)
    if saved:
        monkeypatch.setattr(agent, "_save_attached_images", lambda _images: (None, saved))
    events = asyncio.run(run())
    agent._quota_cooldowns.clear()
    return prompts, events, store.get_session(sid)["messages"][-1]


def _answered(**extra):
    return [
        {"type": "token", "text": "Answer."},
        {"type": "_turn_result", "conversation_id": "", "response": "Answer.", "streamed_any_delta": True, **extra},
    ]


def test_respec_plan_of_the_local_model_is_shown_and_saved(monkeypatch, tmp_path):
    async def dispatch(name, _args):
        return dict(_PLAN)

    call = {"message": {"tool_calls": [{"function": {"name": "poe2_passive_respec", "arguments": {}}}]}}
    responses = [
        _FakeStreamResponse(200, [json.dumps(call), json.dumps({"done": True})]),
        _FakeStreamResponse(200, [json.dumps({"message": {"content": "Answer."}}), json.dumps({"done": True})]),
    ]
    monkeypatch.setattr(local_llm, "dispatch_local_tool", dispatch)
    monkeypatch.setattr(local_llm.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(responses, [], **kw))

    async def turn():
        return [e async for e in local_llm.run_ollama_turn(
            "http://127.0.0.1:11434", model="qwen3:8b", prompt="p", use_native_ollama=True)]

    answer = asyncio.run(turn())
    _, events, saved = _build_turn(monkeypatch, tmp_path, {"ollama": answer}, cli_provider="ollama")
    assert [e["plan"] for e in events if e["type"] == "passive_plan"] == [_PLAN]
    assert saved["passive_plan"] == _PLAN


@pytest.mark.parametrize(("main", "fallback"), [("claude", "ollama"), ("ollama", "claude")])
def test_fallback_gets_the_instructions_it_can_follow(monkeypatch, tmp_path, main, fallback):
    script = {main: [{"type": "_turn_error", "message": "boom", "streamed_any_delta": False}], fallback: _answered()}
    monkeypatch.setattr(agent, "_equip_tool_wanted", lambda *_a: True)
    prompts, _, _ = _build_turn(
        monkeypatch, tmp_path, script, cli_provider=main, cli_fallback_provider=fallback,
        images=["x"], saved=["C:/tmp/shot.png"],
    )
    assert "passive-respec --session" in prompts["claude"] and "equip-compared --session" in prompts["claude"]
    assert "C:/tmp/shot.png" in prompts["claude"]
    assert "scripts/poe2_tool.py" not in prompts["ollama"] and "C:/tmp/shot.png" not in prompts["ollama"]
    assert f'`build_id: "{"a" * 40}"`' in prompts["ollama"]


@pytest.mark.parametrize(("vision", "expected"), [(True, "included as images"), (False, "you cannot see images")])
def test_local_model_is_told_whether_it_sees_the_screenshot(monkeypatch, tmp_path, vision, expected):
    prompts, _, _ = _build_turn(
        monkeypatch, tmp_path, {"ollama": _answered()}, cli_provider="ollama", ollama_vision_enabled=vision,
        images=["x"], saved=["C:/tmp/shot.png"],
    )
    assert expected in prompts["ollama"] and "file reading tool" not in prompts["ollama"]


@pytest.mark.parametrize("provider", ["claude", "ollama"])
def test_price_search_command_goes_only_to_providers_with_a_shell(monkeypatch, tmp_path, provider):
    item = "Item Class: Rings\nRarity: Rare\nDoom Loop\nSapphire Ring\n--------\nItem Level: 80\n--------\n+40 to maximum Life"
    monkeypatch.setattr(agent, "price_check_enabled", lambda: True)
    monkeypatch.setattr(agent, "_format_price_block", lambda _texts: "### PRICE SEARCH FOR THE PASTED ITEM")

    async def compare(_texts):
        return []

    prompts, _, _ = _build_turn(
        monkeypatch, tmp_path, {provider: _answered()}, text=item, compare_items=compare, cli_provider=provider
    )
    assert ("### PRICE SEARCH FOR THE PASTED ITEM" in prompts[provider]) is (provider == "claude")


def _said(text):
    return [json.dumps({"message": {"content": text}}), json.dumps({"done": True})]


_LOOKUP = [
    json.dumps({"message": {"content": "", "tool_calls": [{"function": {"name": "poe2_search_gems", "arguments": {}}}]}}),
    json.dumps({"done": True}),
]


def _local_turn(monkeypatch, *replies):
    monkeypatch.setattr(local_llm, "dispatch_local_tool", AsyncMock(return_value={"gems": [{"name": "Spark"}]}))
    responses = [_FakeStreamResponse(200, lines) for lines in replies]
    monkeypatch.setattr(local_llm.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(responses, [], **kw))

    async def turn():
        return [e async for e in local_llm.run_ollama_turn(
            "http://127.0.0.1:11434", model="qwen3:8b", prompt="p", use_native_ollama=True)]

    return asyncio.run(turn())


@pytest.mark.parametrize("replies", [
    [[json.dumps({"done": True})]],  # nothing at all
    [_said("\n\n")],
    [_LOOKUP, _said("")],  # looked something up, then said nothing
])
def test_empty_reply_of_the_local_model_is_an_error_in_the_chat(monkeypatch, tmp_path, replies):
    turn = _local_turn(monkeypatch, *replies)
    _, events, saved = _build_turn(monkeypatch, tmp_path, {"ollama": turn}, cli_provider="ollama")
    errors = [e["message"] for e in events if e["type"] == "error"]
    assert len(errors) == 1 and "qwen3:8b" in errors[0] and "empty answer" in errors[0]
    assert not [e for e in events if e["type"] == "token"]
    assert saved["role"] == "user"


def test_empty_reply_of_the_local_model_goes_to_the_fallback(monkeypatch, tmp_path):
    turn = _local_turn(monkeypatch, _said("\n"))
    _, events, _ = _build_turn(
        monkeypatch, tmp_path, {"ollama": turn, "claude": _answered()}, cli_provider="ollama", cli_fallback_provider="claude")
    assert "".join(e["text"] for e in events if e["type"] == "token") == "Answer."
    assert not [e for e in events if e["type"] == "error"]


def test_words_before_a_lookup_are_not_the_answer(monkeypatch):
    first = [json.dumps({"message": {"content": "Let me look that up."}}), *_LOOKUP]
    last = _local_turn(monkeypatch, first, _said(""))[-1]
    assert last["type"] == "_turn_error" and last["streamed_any_delta"] is True


def _attempts(monkeypatch, served, *, base="http://127.0.0.1:11434/v1", **config):
    settings = Settings(_env_file=None, **config)
    monkeypatch.setattr(agent, "get_settings", lambda: settings)
    monkeypatch.setattr(agent.shutil, "which", lambda name: name)
    monkeypatch.setattr(agent, "_ollama_endpoint", lambda: (base, ""))
    monkeypatch.setattr(local_llm, "list_local_llm_models", lambda *_a, **_kw: [{"id": m, "label": m} for m in served])
    agent._quota_cooldowns.clear()
    return agent._plan_cli_attempts("hello", "auto", "wiki_only")[0]


@pytest.mark.parametrize("main, fallback", [("opencode", ""), ("agy", "opencode")])
def test_an_ollama_model_chosen_in_opencode_runs_built_in(monkeypatch, main, fallback):
    """OpenCode hands a local model shell commands in a long prompt; built in, it gets real tools."""
    last = _attempts(
        monkeypatch, ["qwen3:30b"], cli_provider=main, cli_fallback_provider=fallback,
        selected_models={"opencode": "ollama/qwen3:30b"},
    )[-1]
    assert (last["provider"], last["model"], last["bin_path"]) == ("ollama", "qwen3:30b", "http")


@pytest.mark.parametrize("model, served", [
    ("ollama/qwen3:30b", []),  # Ollama does not answer where the app looks for it
    ("ollama/qwen3:30b", ["qwen3:8b"]),
    ("anthropic/claude", ["claude"]),
    ("", ["qwen3:30b"]),
])
def test_other_opencode_models_stay_with_opencode(monkeypatch, model, served):
    last = _attempts(monkeypatch, served, cli_provider="opencode", selected_models={"opencode": model})[-1]
    assert (last["provider"], last["model"]) == ("opencode", model)


def test_trade_tool_says_how_to_write_a_mod():
    tool = local_llm_tools._definitions["poe2_trade_search_link"]["function"]["parameters"]["properties"]
    for name in ("category", "stats", "must_stats", "min_matches"):
        assert tool[name].get("description"), name
    assert "+80 to maximum Life" in tool["stats"]["description"]
    assert "Leave it out when the mods" in tool["build_id"]["description"]


def test_local_model_gets_a_short_trade_link_and_the_rules_for_it(monkeypatch, tmp_path):
    long_url = "https://www.pathofexile.com/trade2/search/poe2/Standard?q=%7B%22query%22%3A%7B%7D%2C%22sort%22%3A%7B%22price%22%3A%22asc%22%7D%7D"

    async def search(_spec):
        return {"url": long_url, "query": {"big": 1}, "unresolved": ["stat: Rage 5"], "warnings": ["No trade stat matches 'Rage 5'."]}

    monkeypatch.setattr(local_llm.short_links, "LINKS_DIR", tmp_path)
    monkeypatch.setattr(local_llm_tools, "build_trade_search_link", search)
    call = {"message": {"tool_calls": [{"function": {"name": "poe2_trade_search_link", "arguments": {"stats": ["Rage 5"]}}}]}}
    responses = [_FakeStreamResponse(200, [json.dumps(call), json.dumps({"done": True})]), _FakeStreamResponse(200, _said("ok"))]
    recorded: list[dict[str, Any]] = []
    monkeypatch.setattr(local_llm.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(responses, recorded, **kw))

    async def turn():
        return [e async for e in local_llm.run_ollama_turn(
            "http://127.0.0.1:11434", model="m", prompt="p", use_native_ollama=True)]

    asyncio.run(turn())
    result = json.loads(next(m for m in recorded[1]["json"]["messages"] if m["role"] == "tool")["content"])
    assert "/trade2/poa-" in result["url"] and local_llm.short_links.expand(result["url"]) == long_url
    assert result["how_to_answer"] and result["unresolved"] and "query" not in result
