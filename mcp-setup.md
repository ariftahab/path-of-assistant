# PoE 2 Oracle — MCP Server Setup Guide

> **Instructions for AI Coding Agents (Antigravity / Claude Code / OpenAI Codex / Cursor / Gemini CLI / OpenCode):**
> Use this guide when the user wants to install **Path of Assistant (PoE 2 Oracle)** as a **Model Context Protocol (MCP) server** instead of (or alongside) the full FastAPI + Next.js web application.
> - **IMPORTANT — INFORM THE USER UPFRONT:** Before proceeding with MCP-only setup, explicitly tell the user **which features are disabled in MCP mode** (see Section 1 below) so they can decide between **Full Hybrid Workspace (`SETUP.md`)**, **MCP Server only (`mcp-setup.md`)**, or **both**.
> - MCP mode requires **only Python 3.11+** (no Node.js, no frontend build, no API keys, and no `backend/.env` file required).

---

## 1. What Works vs. What Is Disabled in MCP Mode

MCP mode exposes all deterministic PoE 2 calculation, passive tree, wiki, and build-import engines directly to your AI client over `stdio` — **without** running FastAPI or the Next.js web UI.

### ✅ Available in MCP Mode (13 Tools)
| Tool Name | Capability |
| --- | --- |
| `poe2_tree_search` | Offline search across all 5,422 PoE 2 v1.0 Passive Skill Tree nodes (by name, stat, type, class, or ascendancy). |
| `poe2_tree_path` | Exact BFS shortest passive tree path, passive point cost, and summed route stats from any class/node to target nodes. |
| `poe2_tree_nearby` | Find notable/keystone passives within N hops of an anchor node, with optional stat filtering. |
| `poe2_wiki_search` | Live `poe2wiki.net` MediaWiki search for mechanics, items, skills, and bosses. |
| `poe2_wiki_page` | Fetch full text & metadata of an exact `poe2wiki.net` page. |
| `poe2_query_items` | Structured `poe2wiki.net` Cargo item database queries (name, class, rarity, stat). |
| `poe2_query_skills` | Structured `poe2wiki.net` Cargo skill gem queries (name, weapon restriction, stat). |
| `poe2_parse_items` | Deterministic `Ctrl+C` PoE 2 item parser (exact pDPS, eDPS, Total DPS, crit, defences, resistances). |
| `poe2_import_pob` | Import Path of Building 2 share codes, `pobb.in`, or `pastebin.com` links (authoritative `<PlayerStat>` DPS/Life/ES/Spirit/EHP/resistances, `<Config>`, items, skills, passives). |
| `poe2_list_local_pob_builds` | List saved local Path of Building 2 (`.xml`) builds on your PC. |
| `poe2_import_local_pob` | Read and parse your latest (or selected) local PoB2 `.xml` build file. |
| `poe2_parse_mobalytics` | Parse a `mobalytics.gg/poe-2/builds/...` guide directly over HTTP (zero API keys). |
| `poe2_trade_search_link` | Build a ready-to-open `pathofexile.com/trade2` search URL with filters applied (category, unique/base, pDPS/defences, level cap, price cap, mod filters resolved to official trade stat IDs). |
| `poe2_trade_price` | Live price check for the same filters: cheapest + typical (median) asking price of the ~20 cheapest listings. Near GGG's trade rate limit it sends nothing and returns "try again in N seconds/minutes". |

### ❌ Disabled / Unavailable in MCP Mode
Because standard MCP is text/JSON tool-based, the browser-based visual workspace features from the full app are **not** available in MCP-only mode:
- **Interactive Passive Tree Canvas:** No zoom/pan visual map of the 5,422-node tree or highlighted allocated paths.
- **Equipment Paperdoll:** No visual gear grid with `poe2wiki.net` item artwork or hover tooltips.
- **3-Column Skills & Support Gems Grid:** No visual gem link display.
- **Visual Mobalytics Build Inspector:** No interactive variant switcher panel (raw parsed data only).
- **Drag-to-Chat:** Cannot drag items, gems, or passive nodes straight into chat.
- **Item Paste & Build Memory Modals:** No dedicated side-by-side item comparison modal or Build Memory editor UI (paste `Ctrl+C` items directly into your AI chat instead).
- **Build Environments & SQLite Session Sidebar:** No visual multi-build workspace switcher (chat history is managed by your MCP host client).
- **1-Click Local PoB2 Refresh Button & Custom Mode Toggles (`auto`/`fast`/`deep`):** Ask your AI client to call `poe2_import_local_pob` to refresh, and use your host client's own model selector.

> **Want both?** You can run the full web app (`SETUP.md`) when playing PoE 2 on a second monitor **and** register this MCP server in your AI client at the same time — they share the exact same `backend/.venv` and never conflict.

---

## 2. Prerequisites & Backend Venv Setup

Only **Python 3.11+** is required.

### Windows (PowerShell)
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### macOS / Linux (Bash/Zsh)
```bash
cd backend
python3 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -r requirements.txt
```

All 14 tools work out of the box with **zero API keys and no `.env` file**.

---

## 3. Register the MCP Server in Your AI Client

Replace `<REPO_PATH>` below with the **absolute path** to your cloned repository (for example `C:/dev/poe2-rag` on Windows or `/Users/you/poe2-rag` on macOS/Linux).

### Antigravity / Claude Desktop / Cursor (JSON `mcpServers` config)

**Windows:**
```json
{
  "mcpServers": {
    "poe2-oracle": {
      "command": "<REPO_PATH>/backend/.venv/Scripts/python.exe",
      "args": ["<REPO_PATH>/backend/mcp_server.py"]
    }
  }
}
```

**macOS / Linux:**
```json
{
  "mcpServers": {
    "poe2-oracle": {
      "command": "<REPO_PATH>/backend/.venv/bin/python",
      "args": ["<REPO_PATH>/backend/mcp_server.py"]
    }
  }
}
```

Where to put the JSON config:
- **Antigravity:** MCP Servers config (`mcp_config.json`) in Antigravity settings.
- **Claude Desktop:** `claude_desktop_config.json` (`%APPDATA%\Claude\claude_desktop_config.json` on Windows, `~/Library/Application Support/Claude/claude_desktop_config.json` on macOS).
- **Cursor:** `.cursor/mcp.json` (project) or `~/.cursor/mcp.json` (global).
- **Gemini CLI:** `~/.gemini/settings.json` under `"mcpServers"`.

### Claude Code CLI
```bash
# Windows
claude mcp add poe2-oracle -- "<REPO_PATH>/backend/.venv/Scripts/python.exe" "<REPO_PATH>/backend/mcp_server.py"

# macOS / Linux
claude mcp add poe2-oracle -- "<REPO_PATH>/backend/.venv/bin/python" "<REPO_PATH>/backend/mcp_server.py"
```

### OpenAI Codex CLI
```bash
# Windows
codex mcp add poe2-oracle -- "<REPO_PATH>/backend/.venv/Scripts/python.exe" "<REPO_PATH>/backend/mcp_server.py"

# macOS / Linux
codex mcp add poe2-oracle -- "<REPO_PATH>/backend/.venv/bin/python" "<REPO_PATH>/backend/mcp_server.py"
```

---

## 4. Verify the Installation

Run the MCP test suite from `backend/`:

```powershell
# Windows
cd backend
.\.venv\Scripts\pytest.exe tests/test_mcp_server.py -v
```

```bash
# macOS / Linux
cd backend
./.venv/bin/pytest tests/test_mcp_server.py -v
```

Once registered and restarted, test it in your AI client by asking:
- *"Use `poe2_tree_path` to find the shortest path from Witch to Chaos Inoculation."*
- *"Use `poe2_list_local_pob_builds` to check my saved Path of Building 2 builds."*
