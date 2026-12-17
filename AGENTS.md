# AGENTS.md — PoE 2 Build & Mechanics Oracle

This repository is a local-first **Path of Exile 2** Hybrid Workspace (FastAPI backend + Next.js static frontend) powered by a configurable local AI CLI (`agy`, `gemini`, `codex`, `claude`, or `opencode` via `CLI_PROVIDER`) and deterministic PoE 2 tools.

## Key Guides & Skills
- **First-time setup or environment troubleshooting:** Follow [`SETUP.md`](SETUP.md) step by step — **inform the user** about both **Full Hybrid Workspace** and **MCP Server mode** ([`mcp-setup.md`](mcp-setup.md), explicitly noting that MCP-only mode disables the interactive visual UI panels such as Passive Tree Canvas, Equipment Paperdoll, Skills Grid, Drag-to-Chat, and Build Environments), and **ask the user** which setup mode and (for the web app) which local CLI runtime (`agy`, `gemini`, `codex`, `claude`, `opencode`, `cursor`, `copilot`, `qwen`, `amp`, or `goose`) they want to use before configuring `backend/.env`. Do **not** ask for paid LLM API keys.
- **MCP Server Setup:** See [`mcp-setup.md`](mcp-setup.md) to register `backend/mcp_server.py` (`stdio`) in Antigravity, Claude Desktop/Code, Cursor, Codex, or Gemini CLI.
- **PoE 2 Data & Mechanics Skill:** Read [`.agents/skills/poe2-oracle/SKILL.md`](.agents/skills/poe2-oracle/SKILL.md) whenever querying PoE 2 passives, items, skills, wiki data, or debugging build imports.

## Architecture Quick Map
- `backend/mcp_server.py` — Standalone MCP `stdio` server exposing all 14 deterministic PoE 2 tools (passive tree, wiki/Cargo, item DPS parser, PoB2 import/local XML, Mobalytics parser, trade search links, live trade price check).
- `backend/app/agent.py` — Streams responses from the configured local CLI (`agy`, `gemini`, `codex`, `claude`, or `opencode`) and injects deterministic PoE 2 precomputations, Build Memory, and dragged build elements.
- `backend/app/main.py` — FastAPI API (`/api/chat`, `/api/sessions`, `/api/mobalytics/parse`, `/api/pob/import`, `/api/pob/refresh`, `/api/passive-tree/layout`) + `/api/overlay/*` (state, compare-item, config, launch, SSE events) + serves static `frontend/out`.
- `backend/app/passive_tree.py` + `backend/data/tree.json` — PoE 2 v1.0 Passive Skill Tree (5,422 nodes, BFS shortest-path & stat aggregation).
- `backend/app/item_parser.py` — Deterministic PoE 2 `Ctrl+C` item DPS & resistance parser.
- `backend/app/pob_parser.py` — Path of Building 2 share code, `pobb.in`, and local XML importer (extracts authoritative `<PlayerStat>` & `<Config>` + `poe2wiki.net` artwork enrichment).
- `backend/app/mobalytics_parser.py` — Visual Mobalytics build inspector.
- `backend/app/sessions.py` — SQLite Build Environments & persistent chat memory (`backend/data/sessions.db`, gitignored).
- `backend/scripts/poe2_tool.py` — Deterministic CLI for `tree-search`, `tree-path`, `tree-nearby`, `wiki-search`, `wiki-page`, `items`, `skills`, `trade-link`, and `trade-price`.
- `backend/overlay_app.py` — Windows in-game overlay (pywebview/WebView2 window, Win32 always-on-top, rebindable drawer hotkey held only while PoE 2 or the overlay is in front, Ctrl+C clipboard watcher). Talks to `/api/overlay/*`; supporting modules are `backend/app/item_compare.py`, `pob_engine/` (loads the user's installed PoB2 `lua51.dll` + calc modules in a worker process via ctypes for exact item-swap character DPS; tests stub it via `tests/conftest.py`), `item_translate.py` (non-English Ctrl+C items are translated for PoB2 by `item_text_table.py` from the game's own text in `data/item_text_turkish.json`, refreshed by `scripts/update_item_translations.py`, else by the CLI, accepted only when numbers match and a weapon's base reproduces its shown damage), `weapon_dps.py` (weapon DPS of PoB2-imported gear from its base type, quality and local mods; bases in `data/weapon_bases.json`, refreshed by `scripts/update_weapon_bases.py`), `client_log.py` (Client.txt tailer) and `overlay_state.py` (SSE hub + saved HUD preferences). UI: `frontend/src/components/OverlayHUD.tsx` at `/overlay`.
- `frontend/src/components/` — `ChatInterface.tsx`, `EquipmentPaperdoll.tsx`, `SkillsGrid.tsx`, `PassiveTreeCanvas.tsx`, `MobalyticsPanel.tsx`, `BuildMemoryModal.tsx`, `ItemPasteModal.tsx`.

## Commands
- **Run backend tests:**
  - Windows: `cd backend && .\.venv\Scripts\pytest.exe -v`
  - macOS/Linux: `cd backend && ./.venv/bin/pytest -v`
- **Build static frontend:**
  - Windows: `cd frontend && $env:NEXT_PUBLIC_API_URL=""; npm run build`
  - macOS/Linux: `cd frontend && NEXT_PUBLIC_API_URL="" npm run build`
- **Never commit secrets or local personal state:** Keep `backend/.env` and `backend/data/sessions.db` untracked.
