---
name: poe2-oracle
description: Deterministic Path of Exile 2 (PoE 2) passive skill tree pathing, poe2wiki.net MediaWiki/Cargo item & skill lookups, PoB2 character import, and Ctrl+C item DPS parsing using the repo's local CLI tools.
---

# PoE 2 Oracle Skill

Use this skill whenever answering Path of Exile 2 build/mechanics questions, debugging build parsers, or verifying PoE 2 stats inside this repository. Never guess PoE 2 passive node distances, gem/item stats, or weapon DPS mentally — always query the deterministic local tools first.

## 1. Local Deterministic CLI (`backend/scripts/poe2_tool.py`)

Run from the `backend/` directory using the project's virtual environment Python (`.\.venv\Scripts\python.exe` on Windows, `./.venv/bin/python` on macOS/Linux):

### Passive Skill Tree (PoE 2 v1.0 — 5,422 nodes, local `data/tree.json`)
- **Search nodes:**
  ```bash
  python scripts/poe2_tool.py tree-search --query "lightning damage" --type notable --class-origin Ranger --limit 12
  ```
  `--type` accepts: `all`, `keystone`, `notable`, `ascendancy`, `small`.
  Optional: `--ascendancy <Name>`.
- **Exact BFS shortest path & summed stats:**
  ```bash
  python scripts/poe2_tool.py tree-path --start Ranger --targets "Arcane Archery" "Catlike Agility"
  ```
- **Nearby Keystones & Notables:**
  ```bash
  python scripts/poe2_tool.py tree-nearby --anchor Ranger --max-distance 8 --filter "attack speed"
  ```

### Official `poe2wiki.net` MediaWiki & Cargo API (Cached)
- **Wiki search & full page (preserves stat tables):**
  ```bash
  python scripts/poe2_tool.py wiki-search "Lightning Arrow"
  python scripts/poe2_tool.py wiki-page "Lightning Arrow"
  ```
- **Structured Items (Cargo DB):**
  ```bash
  python scripts/poe2_tool.py items --name "Widowhail" --item-class Bow --rarity Unique
  ```
  Optional: `--stat "Spirit"`
- **Structured Skills (Cargo DB):**
  ```bash
  python scripts/poe2_tool.py skills --name "Spark" --weapon Wand --stat "Projectile"
  ```

### Official `pathofexile.com/trade2` Search Links
- **Build a trade search URL with filters applied** (never hand-write trade URLs or stat IDs; mod text is resolved to official trade stat IDs):
  ```bash
  python scripts/poe2_tool.py trade-link --category "Two-Handed Sword" --rarity rare --min-pdps 450 --stat "+80 to maximum Life" --max-level 45
  python scripts/poe2_tool.py trade-link --name "Greentusk" --corrupted no
  python scripts/poe2_tool.py trade-link --category ring --stat "+40% to Fire Resistance" --stat "pseudo:total maximum Life 60" --max-price 5 --currency exalted
  ```
  Returns `url`, `resolved_stats` and `warnings` (fuzzy matches / unknown names). It only builds the link; it does not fetch listings or prices.
- **Live price check** (same filters; 1 search + up to 2 fetch requests, cached 5 min):
  ```bash
  python scripts/poe2_tool.py trade-price --name "Greentusk"
  python scripts/poe2_tool.py trade-price --category ring --rarity rare --stat "pseudo:total maximum Life 60" --stat "pseudo:total to Fire Resistance 30"
  ```
  Returns `summary`, `price` (cheapest + median of the ~20 cheapest asking prices), `cheapest` listings, `total` and `url`. Near GGG's rate limit it sends nothing and returns `error: rate_limited` with a "try again in N seconds/minutes" `message`: relay it, do not retry. If a filter cannot be matched it also sends nothing and returns `error: unresolved_filters` with the `unresolved` list.
- Pass `--category`, `--name` and `--stat` in **English** PoE 2 terms. Exact lines from the Turkish client (`--category "Yüzük" --stat "Maksimum cana +60"`) are translated with the game's own text table; other languages are not.

## 2. Updating the Passive Tree for Newer PoE 2 Patches

```bash
cd backend
python scripts/update_tree.py 1_0
```

## 3. Rules
- Always query in **English** PoE 2 terminology (even if the user asks in Turkish or another language).
- Never confuse **PoE 1** mechanics with **PoE 2** mechanics.
- Trust deterministic numbers from `poe2_tool.py`, `backend/app/item_parser.py`, and `backend/app/pob_parser.py`.
- Keep official PoE 2 item, skill, ascendancy, and passive node names in English when replying in another language.
