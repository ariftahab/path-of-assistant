export type ModelMode = "auto" | "fast" | "deep";
export type SourcesMode = "wiki_only" | "full";

export interface SourceCitation {
  title: string;
  url: string;
  domain: string;
}

export interface UsageStats {
  input_tokens: number;
  output_tokens: number;
  cache_read_input_tokens: number;
  cache_creation_input_tokens: number;
}

export interface ChatMessagePayload {
  role: "user" | "assistant";
  content: string;
}

export interface ParsedPoEItem {
  item_class?: string;
  rarity?: string;
  name?: string;
  base_type?: string;
  item_level?: number;
  quality?: number;
  dps?: {
    physical_dps: number;
    elemental_dps: number;
    chaos_dps: number;
    total_dps: number;
    attacks_per_second: number;
    critical_hit_chance_pct?: number;
    fire_dps?: number;
    cold_dps?: number;
    lightning_dps?: number;
  };
  defences?: Record<string, number>;
  resistances?: Record<string, number>;
  highlights?: Record<string, number>;
  mods?: string[];
}

export interface CharacterMemory {
  class_name: string;
  ascendancy: string;
  level_or_stage: string;
  main_skills: string[];
  equipped_items: ParsedPoEItem[];
  passive_nodes: string[];
  notes: string;
}

export interface SessionSummary {
  id: string;
  title: string;
  env_key: string;
  env_title: string;
  has_build?: boolean;
  character_memory: CharacterMemory;
  created_at: number;
  updated_at: number;
}

/** An item pasted into the chat, compared with the session's build. */
export interface ChatComparison {
  raw_text: string;
  comparison: OverlayComparisonResult;
}

export interface StoredMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  sources: SourceCitation[];
  comparisons?: ChatComparison[];
  created_at: number;
}

export interface SessionDetail extends SessionSummary {
  messages: StoredMessage[];
  loaded_build?: MobalyticsBuild | null;
}

export interface MobalyticsItem {
  slot: string;
  slot_label: string;
  name: string;
  slug: string;
  item_class: string;
  is_unique: boolean;
  rarity: string;
  icon_url: string;
  stats: string[];
  modifiers: string[];
  runes: string[];
  /** What the socketed runes grant (PoB2 imports); these lines are also in `modifiers`. */
  rune_mods?: string[];
  /** Number of rune sockets (PoB2 imports). */
  sockets?: number;
}

export interface MobalyticsSkill {
  name: string;
  icon_url: string;
  gem_icon_url: string;
  level?: number | null;
  quality?: number | null;
  supports: { name: string; icon_url: string; level?: number | null; quality?: number | null }[];
}

export interface MobalyticsPassives {
  total_selected: number;
  selected_ids: string[];
  keystones: { id?: string; name: string; stats: string[] }[];
  notables: { id?: string; name: string; stats: string[] }[];
  /** PoB2 imports: ids of "+5 to any Attribute" nodes by the attribute picked for them. */
  attribute_overrides?: Record<string, string[]>;
  /** PoB2 imports: jewels socketed in the tree. */
  jewels?: (MobalyticsItem & { node_id?: string })[];
}

export interface MobalyticsVariant {
  id: string;
  title: string;
  items: MobalyticsItem[];
  /** PoB2 imports: the weapons of weapon set 2. */
  swap_items?: MobalyticsItem[];
  skills: MobalyticsSkill[];
  gem_requirements?: { str?: number; dex?: number; int?: number };
  passives: MobalyticsPassives;
}

export interface TreeLayoutNode {
  id: string;
  x: number;
  y: number;
  t: "keystone" | "notable" | "jewel" | "start" | "small";
  n: string;
  s: string[];
}

export interface TreeLayoutData {
  version: string;
  nodes: TreeLayoutNode[];
  edges: [string, string][];
}

export interface PoBCalculatedStats {
  offence?: {
    dps?: number | null;
    dps_source?: string;
    full_dps?: number | null;
    combined_dps?: number | null;
    total_dps?: number | null;
    average_hit?: number | null;
    speed?: number | null;
    crit_chance?: number | null;
    crit_multiplier?: number | null;
    hit_chance?: number | null;
  };
  defence?: {
    life?: number | null;
    life_unreserved?: number | null;
    energy_shield?: number | null;
    mana?: number | null;
    mana_unreserved?: number | null;
    spirit?: number | null;
    spirit_unreserved?: number | null;
    armour?: number | null;
    evasion?: number | null;
    block_chance?: number | null;
    ehp?: number | null;
    phys_max_hit?: number | null;
    fire_max_hit?: number | null;
    cold_max_hit?: number | null;
    lightning_max_hit?: number | null;
    chaos_max_hit?: number | null;
  };
  resistances?: {
    fire?: number | null;
    fire_overcap?: number | null;
    cold?: number | null;
    cold_overcap?: number | null;
    lightning?: number | null;
    lightning_overcap?: number | null;
    chaos?: number | null;
    chaos_overcap?: number | null;
  };
  attributes?: {
    str?: number | null;
    dex?: number | null;
    int?: number | null;
  };
  movement_speed_mod?: number | null;
  raw?: Record<string, number>;
}

export interface PoBConfigSummary {
  title?: string;
  resistance_penalty?: number | string | null;
  enemy_level?: number | null;
  enemy_is_boss?: string | null;
  inputs?: Record<string, unknown>;
}

export interface MobalyticsBuild {
  url: string;
  title: string;
  author: string;
  tags: string[];
  guide_notes: string;
  pob_stats?: PoBCalculatedStats;
  pob_config?: PoBConfigSummary;
  variants: MobalyticsVariant[];
  cached?: boolean;
  session?: SessionDetail;
  /** Items equipped from the overlay or the chat since the last PoB2 import (PoB2 builds only). */
  local_changes?: OverlayLocalChange[];
  /** Refresh PoB2 only: how many local changes the refreshed build replaced. */
  replaced_local_changes?: number;
}

export interface AttachedBuildElement {
  kind: "item" | "skill" | "passive";
  name: string;
  subtitle: string;
  icon_url?: string;
  data: Record<string, unknown>;
}

export type StreamEvent =
  | { type: "meta"; model: string; route_reason: string }
  | { type: "status"; tool: string; label: string }
  | { type: "token"; text: string }
  | { type: "citations"; sources: SourceCitation[] }
  | { type: "comparisons"; comparisons: ChatComparison[] }
  | { type: "session_updated"; session: SessionSummary }
  /** The assistant equipped the compared item during this turn: the session build changed. */
  | {
      type: "build_updated";
      session_id: string;
      loaded_build: MobalyticsBuild;
      character_memory: CharacterMemory;
    }
  | { type: "done"; usage: UsageStats }
  | { type: "error"; message: string };

const API_BASE =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ?? "";

export async function listSessions(): Promise<SessionSummary[]> {
  const res = await fetch(`${API_BASE}/api/sessions`);
  if (!res.ok) throw new Error(`Failed to list sessions (${res.status})`);
  const data = await res.json();
  return data.sessions || [];
}

export async function createSession(
  title = "New Build Session",
  character_memory?: Partial<CharacterMemory>,
  env_key = "general",
  env_title = "General"
): Promise<SessionDetail> {
  const res = await fetch(`${API_BASE}/api/sessions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title, character_memory, env_key, env_title }),
  });
  if (!res.ok) throw new Error(`Failed to create session (${res.status})`);
  return res.json();
}

export async function getSession(sessionId: string): Promise<SessionDetail> {
  const res = await fetch(`${API_BASE}/api/sessions/${sessionId}`);
  if (!res.ok) throw new Error(`Failed to load session (${res.status})`);
  return res.json();
}

export async function updateSession(
  sessionId: string,
  patch: { title?: string; character_memory?: CharacterMemory }
): Promise<SessionDetail> {
  const res = await fetch(`${API_BASE}/api/sessions/${sessionId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  if (!res.ok) throw new Error(`Failed to update session (${res.status})`);
  return res.json();
}

export async function deleteSession(sessionId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/api/sessions/${sessionId}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error(`Failed to delete session (${res.status})`);
}

export async function parsePoE2Items(rawText: string): Promise<ParsedPoEItem[]> {
  const res = await fetch(`${API_BASE}/api/parse-item`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ raw_text: rawText }),
  });
  if (!res.ok) {
    throw new Error(`Failed to parse item (${res.status})`);
  }
  const data = await res.json();
  return data.items || [];
}

export async function getPassiveTreeLayout(): Promise<TreeLayoutData> {
  const res = await fetch(`${API_BASE}/api/passive-tree/layout`);
  if (!res.ok) throw new Error(`Failed to load passive tree layout (${res.status})`);
  return res.json();
}

export async function syncLocalPoB2Build(
  sessionId?: string | null,
  filePath?: string | null
): Promise<MobalyticsBuild> {
  const res = await fetch(`${API_BASE}/api/pob/sync-local`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId || null, file_path: filePath || null }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `Error (${res.status})` }));
    throw new Error(err.detail || `Failed to refresh local PoB2 build (${res.status})`);
  }
  return res.json();
}

export async function importPoB2Build(
  codeOrUrl: string,
  sessionId?: string | null
): Promise<MobalyticsBuild> {
  const res = await fetch(`${API_BASE}/api/pob/import`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code_or_url: codeOrUrl, session_id: sessionId || null }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `Error (${res.status})` }));
    throw new Error(err.detail || `Failed to import PoB2 character (${res.status})`);
  }
  return res.json();
}

export async function parseMobalyticsBuild(
  url: string,
  sessionId?: string | null
): Promise<MobalyticsBuild> {
  const res = await fetch(`${API_BASE}/api/mobalytics/parse`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url, session_id: sessionId || null }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `Error (${res.status})` }));
    throw new Error(err.detail || `Failed to load Mobalytics build (${res.status})`);
  }
  return res.json();
}

export async function streamChat(
  messages: ChatMessagePayload[],
  mode: ModelMode,
  sourcesMode: SourcesMode,
  onEvent: (event: StreamEvent) => void,
  signal?: AbortSignal,
  sessionId?: string | null,
  attachedElements?: AttachedBuildElement[],
  loadedBuildContext?: Record<string, unknown> | null,
  images?: string[]
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      messages,
      mode,
      sources_mode: sourcesMode,
      session_id: sessionId || null,
      attached_elements: attachedElements && attachedElements.length > 0 ? attachedElements : null,
      loaded_build: loadedBuildContext || null,
      images: images && images.length > 0 ? images : null,
    }),
    signal,
  });

  if (!res.ok || !res.body) {
    const errText = await res.text().catch(() => "Unknown server error");
    onEvent({ type: "error", message: `API error (${res.status}): ${errText}` });
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop() || "";

    for (const part of parts) {
      const line = part
        .split("\n")
        .find((l) => l.startsWith("data: "));
      if (!line) continue;
      const jsonStr = line.slice(6).trim();
      if (!jsonStr) continue;
      try {
        const parsed = JSON.parse(jsonStr) as StreamEvent;
        onEvent(parsed);
      } catch {
        // Ignore partial or malformed SSE lines
      }
    }
  }
}

export interface ClientLogState {
  found: boolean;
  log_path: string;
  zone: string;
  area_id: string;
  area_level?: number | null;
  character_name: string;
  character_class: string;
  character_level?: number | null;
  last_event_at: string;
  updated_at: number;
  recent_zones: { zone: string; area_level?: number | null; timestamp: string }[];
}

export interface OverlayPreferences {
  auto_compare_clipboard: boolean;
  auto_hide_outside_poe2: boolean;
  opacity: number;
  click_through: boolean;
}

export interface ResistanceImpact {
  element: "fire" | "cold" | "lightning" | "chaos";
  label: string;
  current: number;
  overcap: number;
  delta: number;
  projected: number;
  projected_uncapped: number;
  status: "drops_below_cap" | "reaches_cap" | "gain" | "loss" | "neutral";
}

/** Exact before/after character stats from equipping the item in the user's own PoB2. */
export interface OverlayCharacterImpact {
  source: "PoB2";
  pob_slot: string;
  slot: string | null;
  dps_stat: string;
  dps_label: string;
  dps_before: number | null;
  dps_after: number | null;
  dps_pct: number | null;
  life_before?: number;
  life_after?: number;
  energy_shield_before?: number;
  energy_shield_after?: number;
  ehp_before?: number;
  ehp_after?: number;
  resistances: Record<string, { before: number; after: number }>;
  /** Mod lines PoB2 could not read; they are left out of the numbers. */
  unsupported?: string[];
  /** True when the item came from a non-English client and was translated for PoB2. */
  translated?: boolean;
}

/** Why a comparison has no PoB2 character result. `code` is stable; `message` is shown on the card. */
export interface OverlayCharacterUnavailable {
  code:
    | "pob2_not_installed"
    | "no_build"
    | "not_pob2_build"
    | "no_pob2_snapshot"
    | "pob2_build_unreadable"
    | "pob2_item_unreadable"
    | "pob2_slot_mismatch"
    | "engine_paused"
    | "translation_failed";
  message: string;
  /** The underlying error text (PoB2's or the translator's), when there is one. */
  detail?: string;
  /** engine_paused only: seconds until PoB2 is tried again. */
  retry_in_s?: number;
}

/** How a non-English item was turned into the English text PoB2 read. */
export interface OverlayTranslationInfo {
  source: "game_data" | "ai_cli";
  cached: boolean;
  /** Set when the weapon base type was changed to match the damage the item shows. */
  note?: string;
}

/** An item equipped into the session build from the overlay or the chat (not saved in PoB2). */
export interface OverlayLocalChange {
  slot: string;
  slot_label: string;
  pob_slot: string;
  item: string;
  replaced: string | null;
  /** Unix time in seconds. */
  at: number;
}

export interface OverlayComparisonResult {
  verdict: "upgrade" | "sidegrade" | "downgrade" | "inspect";
  /** Set once this item was equipped into the session build. */
  applied?: OverlayLocalChange;
  /** The session whose build this was compared against. */
  session_id?: string | null;
  /** PoB2 character DPS is still being worked out (non-English item being translated by the AI CLI). */
  character_pending?: boolean;
  /** Longest the background translation can take before the server gives up, in seconds. */
  character_pending_timeout_s?: number;
  /** Present whenever there is no PoB2 character result and nothing is pending. */
  character_unavailable?: OverlayCharacterUnavailable;
  translation?: OverlayTranslationInfo;
  matched_slot: string | null;
  matched_slot_label: string;
  available_slots: { slot: string; label: string }[];
  candidate: ParsedPoEItem;
  equipped: {
    slot: string;
    name: string;
    rarity: string;
    item_class: string;
    icon_url?: string;
    stats: string[];
    modifiers: string[];
  } | null;
  deltas: {
    dps?: {
      candidate_total: number;
      equipped_total: number;
      diff: number;
      pct: number;
      pdps_diff: number;
      edps_diff: number;
      cdps_diff: number;
    };
    defences?: Record<string, number>;
    resistances?: Record<string, number>;
    highlights?: Record<string, number>;
    character?: OverlayCharacterImpact;
  };
  resistance_impact: ResistanceImpact[];
  warnings: string[];
  summary: string;
}

export interface OverlayBuildSummary {
  title: string;
  url: string;
  class_name: string;
  ascendancy: string;
  level?: number | null;
  pob_stats?: PoBCalculatedStats;
  pob_config?: PoBConfigSummary;
  guide_notes?: string;
  items: MobalyticsItem[];
  skills: MobalyticsSkill[];
  keystones: { id?: string; name: string; stats: string[] }[];
  notables: { id?: string; name: string; stats: string[] }[];
  /** Items equipped from the overlay since the last PoB2 import; Refresh PoB2 replaces them. */
  local_changes?: OverlayLocalChange[];
}

export interface OverlayStateResponse {
  sessions: SessionSummary[];
  active_session: {
    id: string;
    title: string;
    env_key: string;
    env_title: string;
    character_memory: CharacterMemory;
  } | null;
  build: OverlayBuildSummary | null;
  client_log: ClientLogState;
  preferences: OverlayPreferences;
  latest_comparison: OverlayComparisonResult | null;
  latest_comparison_raw: string;
  latest_comparison_at: number;
  /** The native overlay window is open (it applies its own settings). */
  overlay_running: boolean;
  drawer_key: string;
}

export async function getOverlayState(
  sessionId?: string | null
): Promise<OverlayStateResponse> {
  const qs = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
  const res = await fetch(`${API_BASE}/api/overlay/state${qs}`);
  if (!res.ok) throw new Error(`Failed to fetch overlay state (${res.status})`);
  return res.json();
}

export async function compareOverlayItem(
  rawText: string,
  options?: {
    sessionId?: string | null;
    slotOverride?: string | null;
    source?: "manual" | "clipboard" | "hotkey";
  }
): Promise<{ session_id: string | null; comparison: OverlayComparisonResult }> {
  const res = await fetch(`${API_BASE}/api/overlay/compare-item`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      raw_text: rawText,
      session_id: options?.sessionId || null,
      slot_override: options?.slotOverride || null,
      source: options?.source || "manual",
    }),
  });
  if (!res.ok) {
    let detail = `Item compare failed (${res.status})`;
    try {
      const err = await res.json();
      if (err?.detail) detail = err.detail;
    } catch {}
    throw new Error(detail);
  }
  return res.json();
}

export interface OverlayLocalChangeResponse {
  ok: boolean;
  session_id: string;
  message: string;
  local_changes: OverlayLocalChange[];
  /** The comparison on screen recomputed against the changed build (null when there is none). */
  comparison: OverlayComparisonResult | null;
  loaded_build: MobalyticsBuild;
}

async function postLocalChange(
  path: string,
  body: Record<string, unknown>,
  fallback: string
): Promise<OverlayLocalChangeResponse> {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = `${fallback} (${res.status})`;
    try {
      const err = await res.json();
      if (typeof err?.detail === "string") detail = err.detail;
    } catch {}
    throw new Error(detail);
  }
  return res.json();
}

/** The player equipped this item in game: put it into the session build as a local change. */
export async function equipOverlayItem(
  sessionId: string,
  rawText: string,
  slot: string
): Promise<OverlayLocalChangeResponse> {
  return postLocalChange(
    "/api/overlay/equip-item",
    { session_id: sessionId, raw_text: rawText, slot },
    "Could not equip the item"
  );
}

/** Discard every local change of the session and restore the build as imported from PoB2. */
export async function undoOverlayLocalChanges(
  sessionId: string
): Promise<OverlayLocalChangeResponse> {
  return postLocalChange(
    "/api/overlay/undo-local-changes",
    { session_id: sessionId },
    "Could not undo the local changes"
  );
}

export async function clearOverlayComparison(): Promise<void> {
  await fetch(`${API_BASE}/api/overlay/clear-comparison`, { method: "POST" });
}

export async function updateOverlayConfig(patch: {
  client_txt_path?: string;
  auto_compare_clipboard?: boolean;
  auto_hide_outside_poe2?: boolean;
  opacity?: number;
  click_through?: boolean;
}): Promise<{ preferences: OverlayPreferences; client_log: ClientLogState }> {
  const res = await fetch(`${API_BASE}/api/overlay/config`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  if (!res.ok) {
    let detail = `Failed to update overlay config (${res.status})`;
    try {
      const err = await res.json();
      if (typeof err?.detail === "string") detail = err.detail;
    } catch {}
    throw new Error(detail);
  }
  return res.json();
}

/** Ask the running overlay window to do something (see OverlayHUD.applyOverlayCommand). */
export async function sendOverlayCommand(
  command: "set_drawer_key" | "reset_drawer_key" | "quit",
  payload?: Record<string, unknown>
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/overlay/command`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ command, payload: payload ?? null }),
  });
  if (!res.ok) throw new Error(`Could not reach the overlay (${res.status})`);
}

/** A compared item as a chat attachment. */
export function comparisonElement(comparison: OverlayComparisonResult): AttachedBuildElement {
  return {
    kind: "item",
    name: comparison.candidate.name || comparison.candidate.base_type || "Candidate Item",
    subtitle: `${comparison.matched_slot_label} (${comparison.verdict.toUpperCase()})`,
    data: {
      source: "overlay_compare",
      verdict: comparison.verdict,
      candidate: comparison.candidate,
      equipped: comparison.equipped,
      deltas: comparison.deltas,
      resistance_impact: comparison.resistance_impact,
      warnings: comparison.warnings,
      summary: comparison.summary,
    },
  };
}

/** The question and attachment behind "Ask AI: should I equip this?" (overlay and main app). */
export function askAboutComparison(comparison: OverlayComparisonResult): {
  prompt: string;
  element: AttachedBuildElement;
} {
  const name = comparison.candidate.name || comparison.candidate.base_type || "this item";
  return {
    prompt: `Should I swap in "${name}" for my ${comparison.matched_slot_label}? Summary: ${comparison.summary}. Give a concise 3-bullet verdict considering my PoB2 build and resistance caps.`,
    element: comparisonElement(comparison),
  };
}

export function getOverlayEventsUrl(): string {
  return `${API_BASE}/api/overlay/events`;
}

export async function launchInGameOverlay(): Promise<{
  launched: boolean;
  already_running: boolean;
  message: string;
}> {
  const res = await fetch(`${API_BASE}/api/overlay/launch`, {
    method: "POST",
  });
  if (!res.ok) {
    let detail = `Failed to launch overlay (${res.status})`;
    try {
      const err = await res.json();
      if (err?.detail) detail = err.detail;
    } catch {}
    throw new Error(detail);
  }
  return res.json();
}

export interface ItemAnalyzerDetails {
  rarity: string;
  item_level: string | null;
  level_req: string | null;
  quality: string | null;
  sockets: string;
  runes: string[];
  props: Record<string, string>;
  implicits: string[];
  explicits: string[];
  corrupted: boolean;
}

export interface ItemAnalyzerAffix {
  type: string;
  affix: string;
  tier: number | null;
  level: number | null;
  lines: string[];
}

export interface ItemAnalyzerPriority {
  rank: number;
  text: string;
  optional: boolean;
}

export interface ItemAnalyzerTargetSlot {
  slot: string;
  slot_label: string;
  source_inventory_id: string;
  base_hint: string;
  unique_name: string | null;
  priorities: ItemAnalyzerPriority[];
  notes: string[];
  level_interval: [number, number] | null;
  weapon_set?: number | null;
  weapon_hand?: "main" | "off" | null;
}

export interface ItemAnalyzerTargetSkill {
  id: string;
  name: string;
  supports: { id: string; name: string }[];
}

export interface ItemAnalyzerTargetStage {
  id: string;
  name: string;
  file: string;
  order: number;
  slots: Record<string, ItemAnalyzerTargetSlot>;
  skills: ItemAnalyzerTargetSkill[];
  passives_count: number;
  description_notes: string[];
}

export interface ItemAnalyzerTarget {
  source: string;
  filename: string;
  name: string;
  author: string;
  link: string;
  ascendancy: string;
  ascendancy_name: string;
  description_notes: string[];
  stages: ItemAnalyzerTargetStage[];
  selected_stage_id: string | null;
}

export interface ItemAnalyzerTargetSummary {
  name: string;
  source: string;
  filename: string;
  author: string;
  link: string;
  ascendancy: string;
  ascendancy_name: string;
  stage_id: string | null;
  stage_name: string;
  archetypes: string[];
}

export interface ItemAnalyzerLookForItem {
  text: string;
  status: "met" | "partial" | "missing" | "info";
  optional?: boolean;
  kind?: string;
  rank?: number;
  source_id?: string;
  source_title?: string;
  url?: string;
}

export interface ItemAnalyzerLookForBlock {
  source: "target" | "build" | "general" | string;
  title: string;
  items: ItemAnalyzerLookForItem[];
}

export interface ItemAnalyzerItem {
  slot: string;
  kind: string;
  name: string;
  short_name: string;
  base: string;
  rarity: string;
  ilvl: string | number | null;
  is_unique: boolean;
  rating: string;
  flags: string[];
  reason: string;
  look_for: string;
  look_for_blocks: ItemAnalyzerLookForBlock[];
  impact: string;
  details: ItemAnalyzerDetails;
  affixes: ItemAnalyzerAffix[];
}

export interface MissingTargetSlot {
  slot_key: string;
  slot_label: string;
  base_hint: string;
  unique_name: string;
  weapon_set: number;
  weapon_hand: string;
  priorities: ItemAnalyzerPriority[];
}

export interface ItemAnalyzerResponse {
  ok: boolean;
  generated_at: string;
  res_penalty: number;
  base: Record<string, number | boolean | string | null>;
  main_skill: { name?: string; socketGroup?: number; gems?: string[] };
  character: {
    title: string;
    class_name: string;
    ascendancy: string;
    level?: string | number | null;
  } | null;
  target: ItemAnalyzerTargetSummary | null;
  missing_target_slots?: MissingTargetSlot[];
  items: ItemAnalyzerItem[];
  report: string;
}

export interface EndgameGuide {
  title: string;
  build_name: string;
  level: number;
  class: string;
  guide_url: string;
  poe_ninja_url: string;
  summary_cards: { title: string; value: string; sub: string }[];
  mechanics: string[];
  rotation: string[];
  tips: string[];
  gems: { name: string; role: string; supports: string[]; note: string }[];
  keystones: string[];
  notables: string[];
  gear: { slot: string; base: string; affixes: string[]; notes: string }[];
  flasks_charms: string[];
  endgame_checks: string[];
  common_mistakes: string[];
  waystone_avoid: string[];
}

export async function analyzeSessionItems(sessionId?: string | null): Promise<ItemAnalyzerResponse> {
  const res = await fetch(`${API_BASE}/api/item-analyzer/audit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId || null }),
  });
  if (!res.ok) {
    let detail = `Item Analyzer failed (${res.status})`;
    try {
      const err = await res.json();
      if (typeof err?.detail === "string") detail = err.detail;
    } catch {}
    throw new Error(detail);
  }
  return res.json();
}

export async function getEndgameGuide(): Promise<EndgameGuide> {
  const res = await fetch(`${API_BASE}/api/item-analyzer/endgame`);
  if (!res.ok) throw new Error(`Could not load the endgame guide (${res.status})`);
  return res.json();
}

async function analyzerJsonError(res: Response, fallback: string): Promise<Error> {
  let detail = `${fallback} (${res.status})`;
  try {
    const err = await res.json();
    if (typeof err?.detail === "string") detail = err.detail;
  } catch {}
  return new Error(detail);
}

export async function parseAnalyzerTarget(
  filename: string,
  contentBase64: string,
  sessionId?: string | null
): Promise<{ ok: boolean; target: ItemAnalyzerTarget; suggested_stage_id: string | null }> {
  const res = await fetch(`${API_BASE}/api/item-analyzer/target/parse`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      filename,
      content_base64: contentBase64,
      session_id: sessionId || null,
    }),
  });
  if (!res.ok) throw await analyzerJsonError(res, "Could not read the build target");
  return res.json();
}

export async function saveAnalyzerTarget(
  sessionId: string,
  filename: string,
  contentBase64: string,
  stageId?: string | null
): Promise<{ ok: boolean; session_id: string; target: ItemAnalyzerTarget }> {
  const res = await fetch(`${API_BASE}/api/item-analyzer/target`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      session_id: sessionId,
      filename,
      content_base64: contentBase64,
      stage_id: stageId || null,
    }),
  });
  if (!res.ok) throw await analyzerJsonError(res, "Could not save the build target");
  return res.json();
}

export async function getAnalyzerTarget(sessionId: string): Promise<ItemAnalyzerTarget | null> {
  const res = await fetch(
    `${API_BASE}/api/item-analyzer/target?session_id=${encodeURIComponent(sessionId)}`
  );
  if (!res.ok) throw await analyzerJsonError(res, "Could not load the build target");
  const data = await res.json();
  return data.target || null;
}

export async function deleteAnalyzerTarget(sessionId: string): Promise<void> {
  const res = await fetch(
    `${API_BASE}/api/item-analyzer/target?session_id=${encodeURIComponent(sessionId)}`,
    { method: "DELETE" }
  );
  if (!res.ok) throw await analyzerJsonError(res, "Could not remove the build target");
}
