from functools import lru_cache
from typing import Literal, get_args

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

CliProvider = Literal[
    "agy",
    "codex",
    "claude",
    "opencode",
    "cursor",
    "copilot",
    "qwen",
    "amp",
    "goose",
    "ollama",
]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Local CLI runtime provider (agy | codex | claude | opencode | cursor | copilot | qwen | amp | goose)
    cli_provider: CliProvider = "agy"
    cli_timeout_seconds: int = 120
    # Optional second CLI used when the main one fails before answering (e.g. agy quota reached).
    # Same values as CLI_PROVIDER; leave blank to disable.
    cli_fallback_provider: str = ""

    # Antigravity (agy) CLI configuration
    agy_bin: str = "agy"
    agy_fast_model: str = "gemini-4-neon-low"
    agy_auto_model: str = "gemini-4-neon-medium"
    agy_deep_model: str = "gemini-4-neon-high"
    agy_timeout_seconds: int = 120
    # One model per CLI for every chat turn, picked in the Settings dialog (missing = fast/auto/deep models)
    selected_models: dict[str, str] = {}

    # OpenAI Codex CLI configuration (empty string = use Codex CLI default model)
    codex_bin: str = "codex"
    codex_fast_model: str = ""
    codex_auto_model: str = ""
    codex_deep_model: str = ""

    # Claude Code CLI configuration (use at your own risk / API auth recommended per Anthropic ToS)
    claude_bin: str = "claude"
    claude_fast_model: str = "haiku"
    claude_auto_model: str = "sonnet"
    claude_deep_model: str = "opus"

    # OpenCode CLI configuration (empty string = use OpenCode's default model; or set provider/model)
    opencode_bin: str = "opencode"
    opencode_fast_model: str = ""
    opencode_auto_model: str = ""
    opencode_deep_model: str = ""

    # Cursor Agent CLI configuration (`agent` or `cursor-agent`; empty = Cursor CLI default model)
    cursor_bin: str = "agent"
    cursor_fast_model: str = ""
    cursor_auto_model: str = ""
    cursor_deep_model: str = ""

    # GitHub Copilot CLI configuration (empty = Copilot CLI default model)
    copilot_bin: str = "copilot"
    copilot_fast_model: str = ""
    copilot_auto_model: str = ""
    copilot_deep_model: str = ""

    # Qwen Code CLI configuration (empty = Qwen Code default model)
    qwen_bin: str = "qwen"
    qwen_fast_model: str = ""
    qwen_auto_model: str = ""
    qwen_deep_model: str = ""

    # Sourcegraph Amp CLI configuration (empty = Amp default model)
    amp_bin: str = "amp"
    amp_fast_model: str = ""
    amp_auto_model: str = ""
    amp_deep_model: str = ""

    # Block Goose CLI configuration (empty = Goose default model)
    goose_bin: str = "goose"
    goose_fast_model: str = ""
    goose_auto_model: str = ""
    goose_deep_model: str = ""

    # Built-in Ollama / OpenAI-compatible HTTP provider (no bridge CLI needed).
    # Works with Ollama (native /api/chat with num_ctx) and any OpenAI-compatible endpoint.
    ollama_base_url: str = "http://127.0.0.1:11434/v1"
    ollama_api_key: str = ""
    ollama_fast_model: str = "qwen3:4b"
    ollama_auto_model: str = "qwen3:8b"
    ollama_deep_model: str = "qwen3:14b"
    ollama_num_ctx: int = 32768
    ollama_vision_enabled: bool = False
    ollama_timeout_seconds: int = 180

    # Optional external services
    redis_url: str = ""
    tavily_api_key: str = ""
    jina_api_key: str = ""

    # Optional Path of Exile 2 Client.txt path for the In-Game Overlay (auto-detected if blank)
    poe2_client_txt: str = ""

    # Optional Path of Building 2 install folder for exact overlay character DPS (auto-detected if blank)
    pob2_install_dir: str = ""

    # Live trade price check (opt-in, off by default). It uses the trade site's undocumented
    # api/trade2 endpoints, which Grinding Gear Games has not approved; use at your own risk.
    # Read on every check by app/tools/trade_price.py (price_check_enabled), because the CLI
    # tool and the MCP server are separate processes.
    trade_price_check_enabled: bool = False

    cache_ttl_seconds: int = 43200  # 12 hours
    max_page_chars: int = 12000

    cors_origins: str = "http://localhost:3000,http://localhost:3001"

    @field_validator("cli_provider", mode="before")
    @classmethod
    def _replace_removed_cli(cls, value: object) -> object:
        # Gemini CLI support was removed: an old .env that names it must not stop the app from starting
        return "agy" if isinstance(value, str) and value.strip().lower() == "gemini" else value

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def fallback_cli_provider(self) -> str | None:
        """The configured fallback CLI, or None when unset, unknown or the same as the main one."""
        fb = (self.cli_fallback_provider or "").strip().lower()
        if not fb or fb == self.cli_provider or fb not in get_args(CliProvider):
            return None
        return fb

    def active_cli_bin(self) -> str:
        return self.cli_bin_for(self.cli_provider)

    def cli_bin_for(self, provider: str) -> str:
        return {
            "agy": self.agy_bin,
            "codex": self.codex_bin,
            "claude": self.claude_bin,
            "opencode": self.opencode_bin,
            "cursor": self.cursor_bin,
            "copilot": self.copilot_bin,
            "qwen": self.qwen_bin,
            "amp": self.amp_bin,
            "goose": self.goose_bin,
            "ollama": "",
        }[provider]

    def active_cli_models(self) -> dict[str, str]:
        return self.cli_models_for(self.cli_provider)

    def cli_models_for(self, provider: str) -> dict[str, str]:
        model_map = {
            "agy": (self.agy_fast_model, self.agy_auto_model, self.agy_deep_model),
            "codex": (self.codex_fast_model, self.codex_auto_model, self.codex_deep_model),
            "claude": (self.claude_fast_model, self.claude_auto_model, self.claude_deep_model),
            "opencode": (self.opencode_fast_model, self.opencode_auto_model, self.opencode_deep_model),
            "cursor": (self.cursor_fast_model, self.cursor_auto_model, self.cursor_deep_model),
            "copilot": (self.copilot_fast_model, self.copilot_auto_model, self.copilot_deep_model),
            "qwen": (self.qwen_fast_model, self.qwen_auto_model, self.qwen_deep_model),
            "amp": (self.amp_fast_model, self.amp_auto_model, self.amp_deep_model),
            "goose": (self.goose_fast_model, self.goose_auto_model, self.goose_deep_model),
            "ollama": (self.ollama_fast_model, self.ollama_auto_model, self.ollama_deep_model),
        }
        fast, auto, deep = model_map[provider]
        return {"fast": fast, "auto": auto, "deep": deep}

    def active_cli_timeout(self) -> int:
        return self.cli_timeout_for(self.cli_provider)

    def cli_timeout_for(self, provider: str) -> int:
        if provider == "agy":
            return self.agy_timeout_seconds
        if provider == "ollama":
            return self.ollama_timeout_seconds
        return self.cli_timeout_seconds


@lru_cache
def get_settings() -> Settings:
    return Settings()
