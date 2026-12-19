"use client";

import { AlertTriangle, CheckCircle2, Loader2, Shield, Sparkles, Trash2 } from "lucide-react";
import { OverlayComparisonResult } from "@/lib/api";

interface ComparisonCardProps {
  comparison: OverlayComparisonResult;
  /** The background translation never reported back. */
  pendingTimedOut: boolean;
  isEquipping: boolean;
  equipError: string;
  onSelectSlot: (slot: string) => void;
  onClear?: () => void;
  onEquip: () => void;
  onAskAI: () => void;
  askAIDisabled?: boolean;
}

function rarityTextClass(rarity?: string | null): string {
  switch ((rarity || "").toLowerCase()) {
    case "unique":
      return "text-[#e08245]";
    case "rare":
      return "text-[#f2d079]";
    case "magic":
      return "text-[#8ea6ff]";
    default:
      return "text-[#e6dfd7]";
  }
}

function verdictStyle(verdict: OverlayComparisonResult["verdict"]): {
  label: string;
  cls: string;
} {
  switch (verdict) {
    case "upgrade":
      return {
        label: "UPGRADE",
        cls: "border-emerald-500/45 bg-emerald-500/15 text-emerald-300",
      };
    case "downgrade":
      return {
        label: "DOWNGRADE",
        cls: "border-rose-500/45 bg-rose-500/15 text-rose-300",
      };
    case "sidegrade":
      return {
        label: "SIDEGRADE",
        cls: "border-[#dfba78]/45 bg-[#dfba78]/15 text-[#f2d291]",
      };
    default:
      return {
        label: "INSPECT",
        cls: "border-zinc-500/40 bg-zinc-500/15 text-zinc-200",
      };
  }
}

/** Item comparison against the equipped gear: shared by the overlay and the main app. */
export default function ComparisonCard({
  comparison,
  pendingTimedOut,
  isEquipping,
  equipError,
  onSelectSlot,
  onClear,
  onEquip,
  onAskAI,
  askAIDisabled = false,
}: ComparisonCardProps) {
  const vStyle = verdictStyle(comparison.verdict);
  const dpsDelta = comparison.deltas.dps;
  const character = comparison.deltas.character;
  const characterShown = Boolean(
    character && character.dps_after !== null && character.dps_before !== null
  );
  const translation = comparison.translation;
  const characterPending = !character && Boolean(comparison.character_pending);
  const characterMissing = comparison.character_unavailable;
  const defDeltas = comparison.deltas.defences || {};
  const hiDeltas = comparison.deltas.highlights || {};
  const applied = comparison.applied;
  // "Equipped" needs PoB2's result for exactly the slot shown (for rings: the one selected)
  const canEquip =
    !applied &&
    characterShown &&
    Boolean(comparison.session_id) &&
    Boolean(comparison.matched_slot) &&
    character?.slot === comparison.matched_slot;

  return (
    <div className="space-y-2.5">
      {/* Verdict + Slot Selector */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span
            className={`rounded border px-2 py-0.5 font-mono text-[11px] font-bold tracking-wider ${vStyle.cls}`}
          >
            {vStyle.label}
          </span>
          <span className="text-[11px] text-[#a69590]">
            vs. <strong className="text-[#efe6da]">{comparison.matched_slot_label}</strong>
          </span>
        </div>

        <div className="flex items-center gap-1">
          {comparison.available_slots.length > 1 &&
            comparison.available_slots.map((s) => (
              <button
                key={s.slot}
                type="button"
                onClick={() => onSelectSlot(s.slot)}
                className={`rounded px-1.5 py-0.5 text-[10.5px] font-medium transition ${
                  comparison.matched_slot === s.slot
                    ? "border border-[#dfba78]/60 bg-[#241612] text-[#dfba78]"
                    : "border border-[#2f1c1e] bg-[#120a0b] text-[#9b8984] hover:text-[#efe6da]"
                }`}
              >
                {s.label}
              </button>
            ))}
          {onClear && (
<button
            type="button"
            onClick={onClear}
            title="Clear compared item"
            className="inline-flex items-center gap-1 rounded border border-[#3a2224] bg-[#140a0b] px-1.5 py-0.5 text-[10.5px] text-[#b49f99] transition hover:border-rose-500/50 hover:text-rose-200"
          >
            <Trash2 className="h-3 w-3" />
            Clear
          </button>
)}
        </div>
      </div>

      {/* Item Header */}
      <div className="rounded-lg border border-[#3d2324] bg-[#110809] p-3">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div
              className={`truncate font-serif text-sm font-semibold ${rarityTextClass(
                comparison.candidate.rarity
              )}`}
            >
              {comparison.candidate.name || comparison.candidate.base_type || "Item"}
            </div>
            {comparison.candidate.base_type &&
              comparison.candidate.base_type !== comparison.candidate.name && (
                <div className="truncate text-[11px] text-[#a69590]">
                  {comparison.candidate.base_type}
                </div>
              )}
          </div>
          <div className="shrink-0 text-right font-mono text-[10.5px] text-[#8a7671]">
            {comparison.candidate.item_class || ""}
            {comparison.candidate.item_level ? ` · iLvl ${comparison.candidate.item_level}` : ""}
          </div>
        </div>

        {comparison.equipped && (
          <div className="mt-2 flex items-center justify-between border-t border-[#261416] pt-1.5 text-[11px] text-[#8f7c77]">
            <span className="truncate">
              Equipped: <span className="text-[#d6c9bf]">{comparison.equipped.name}</span>
            </span>
          </div>
        )}
      </div>

      {/* Character DPS from the user's own PoB2 (exact) */}
      {character && character.dps_after !== null && character.dps_before !== null && (
        <div className="rounded-lg border border-[#dfba78]/40 bg-gradient-to-b from-[#21140f] to-[#110809] p-3">
          <div className="flex items-baseline justify-between gap-2">
            <div>
              <div className="text-[10px] uppercase tracking-wider text-[#c9a86a]">
                Character {character.dps_label} · PoB2
              </div>
              <div className="font-mono text-xl font-bold text-[#f3cf88]">
                {Math.round(character.dps_after).toLocaleString()}
                <span className="ml-1.5 text-xs font-normal text-[#8e7a74]">
                  (was {Math.round(character.dps_before).toLocaleString()})
                </span>
              </div>
            </div>
            {character.dps_pct !== null && (
              <div
                className={`rounded-md border px-2 py-1 font-mono text-sm font-bold ${
                  character.dps_pct > 0
                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                    : character.dps_pct < 0
                    ? "border-rose-500/40 bg-rose-500/15 text-rose-300"
                    : "border-zinc-600/40 bg-zinc-700/20 text-zinc-300"
                }`}
              >
                {character.dps_pct > 0 ? "+" : ""}
                {character.dps_pct}%
              </div>
            )}
          </div>
          <div className="mt-2 flex flex-wrap gap-1.5 font-mono text-[11px]">
            {(
              [
                ["Life", character.life_before, character.life_after],
                ["ES", character.energy_shield_before, character.energy_shield_after],
                ["EHP", character.ehp_before, character.ehp_after],
              ] as [string, number | undefined, number | undefined][]
            )
              .filter(
                ([, before, after]) =>
                  before !== undefined && after !== undefined && Math.round(after) !== Math.round(before)
              )
              .map(([label, before, after]) => (
                <span
                  key={label}
                  className={`rounded border px-1.5 py-0.5 ${
                    (after as number) > (before as number)
                      ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                      : "border-rose-500/30 bg-rose-500/10 text-rose-300"
                  }`}
                >
                  {label} {Math.round(before as number).toLocaleString()} → {Math.round(after as number).toLocaleString()}
                </span>
              ))}
            <span className="rounded border border-[#2d1a1c] bg-[#0c0607] px-1.5 py-0.5 text-[#8f7c77]">
              as {character.pob_slot}, calculated by your PoB2
              {translation?.source === "game_data"
                ? " (item translated with the game's own text)"
                : translation?.source === "ai_cli"
                ? " (item translated by the AI CLI)"
                : character.translated
                ? " (item translated to English)"
                : ""}
            </span>
          </div>
          {character.unsupported && character.unsupported.length > 0 && (
            <div className="mt-1.5 text-[10px] text-[#a08a7f]">
              PoB2 could not read {character.unsupported.length} line
              {character.unsupported.length > 1 ? "s" : ""}, left out of these numbers:{" "}
              {character.unsupported.join(" · ")}
            </div>
          )}
        </div>
      )}
      {characterPending && !pendingTimedOut && (
        <div className="rounded-lg border border-[#dfba78]/25 bg-[#120a0b] p-2.5 text-[11px] text-[#c9a86a]">
          <span className="animate-pulse">The AI CLI is translating this item for PoB2…</span>{" "}
          The game&apos;s own text table did not know every line. Character DPS appears here when
          the CLI answers; it has up to 90 seconds per attempt.
        </div>
      )}
      {characterPending && pendingTimedOut && (
        <div className="rounded-lg border border-[#3a2a22] bg-[#120a0b] p-2.5 text-[11px] text-[#b49f99]">
          No character DPS: the translation did not come back in time. Copy the item again to
          retry.
        </div>
      )}

      {/* Weapon DPS Delta */}
      {dpsDelta ? (
        <div className="rounded-lg border border-[#4c2d23] bg-gradient-to-b from-[#1a0e10] to-[#110809] p-3">
          <div className="flex items-baseline justify-between gap-2">
            <div>
              <div className="text-[10px] uppercase tracking-wider text-[#9c8983]">
                Weapon Total DPS
                {!characterShown && (
                  <span className="ml-1 normal-case tracking-normal text-[#8a7671]">
                    · fallback: the weapon alone, not your character
                  </span>
                )}
              </div>
              <div className="font-mono text-xl font-bold text-[#f3cf88]">
                {dpsDelta.candidate_total.toLocaleString()}
                <span className="ml-1.5 text-xs font-normal text-[#8e7a74]">
                  (was {dpsDelta.equipped_total.toLocaleString()})
                </span>
              </div>
            </div>
            <div
              className={`rounded-md border px-2 py-1 font-mono text-sm font-bold ${
                dpsDelta.diff > 0
                  ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                  : dpsDelta.diff < 0
                  ? "border-rose-500/40 bg-rose-500/15 text-rose-300"
                  : "border-zinc-600/40 bg-zinc-700/20 text-zinc-300"
              }`}
            >
              {dpsDelta.pct > 0 ? "+" : ""}
              {dpsDelta.pct}%
            </div>
          </div>
          <div className="mt-2 flex flex-wrap gap-1.5 font-mono text-[11px]">
            {dpsDelta.pdps_diff !== 0 && (
              <span className="rounded border border-[#2d1a1c] bg-[#0c0607] px-1.5 py-0.5 text-[#dcd1c7]">
                pDPS {dpsDelta.pdps_diff > 0 ? "+" : ""}
                {dpsDelta.pdps_diff}
              </span>
            )}
            {dpsDelta.edps_diff !== 0 && (
              <span className="rounded border border-[#2d1a1c] bg-[#0c0607] px-1.5 py-0.5 text-[#8fc7f8]">
                eDPS {dpsDelta.edps_diff > 0 ? "+" : ""}
                {dpsDelta.edps_diff}
              </span>
            )}
            {dpsDelta.cdps_diff !== 0 && (
              <span className="rounded border border-[#2d1a1c] bg-[#0c0607] px-1.5 py-0.5 text-[#d8b4fe]">
                cDPS {dpsDelta.cdps_diff > 0 ? "+" : ""}
                {dpsDelta.cdps_diff}
              </span>
            )}
          </div>
        </div>
      ) : comparison.candidate.dps?.total_dps ? (
        <div className="rounded-lg border border-[#4c2d23] bg-[#140a0b] p-3">
          <div className="flex items-baseline justify-between">
            <span className="text-[10px] uppercase tracking-wider text-[#9c8983]">
              Parsed Total DPS
            </span>
            <span className="font-mono text-lg font-bold text-[#f3cf88]">
              {comparison.candidate.dps.total_dps.toLocaleString()}
            </span>
          </div>
          <div className="mt-1 flex flex-wrap gap-2 font-mono text-[11px] text-[#a69590]">
            <span>pDPS {comparison.candidate.dps.physical_dps}</span>
            <span>eDPS {comparison.candidate.dps.elemental_dps}</span>
            <span>APS {comparison.candidate.dps.attacks_per_second}</span>
          </div>
        </div>
      ) : null}

      {/* Why there is no PoB2 character DPS (display only) */}
      {!characterShown && !characterPending && characterMissing && (
        <div
          className="rounded-lg border border-[#3a2a22] bg-[#120a0b] p-2.5 text-[11px] leading-snug text-[#b49f99]"
          data-reason={characterMissing.code}
        >
          <span className="font-semibold text-[#c9a86a]">No character DPS.</span>{" "}
          {characterMissing.message}
          {characterMissing.detail && (
            <span className="mt-0.5 block text-[10px] text-[#8a7671]">{characterMissing.detail}</span>
          )}
        </div>
      )}
      {translation?.note && (
        <div className="rounded-lg border border-amber-500/35 bg-amber-500/10 p-2.5 text-[11px] leading-snug text-amber-200">
          {translation.note}
        </div>
      )}

      {/* Defences & Highlights Delta Pills */}
      {(Object.keys(defDeltas).length > 0 || Object.keys(hiDeltas).length > 0) && (
        <div className="flex flex-wrap gap-1.5">
          {Object.entries(hiDeltas).map(([k, v]) => (
            <span
              key={k}
              className={`rounded border px-2 py-0.5 font-mono text-[11px] font-semibold ${
                v > 0
                  ? "border-emerald-500/35 bg-emerald-500/12 text-emerald-300"
                  : "border-rose-500/35 bg-rose-500/12 text-rose-300"
              }`}
            >
              {v > 0 ? "+" : ""}
              {v} {k.replace("max_", "").replace("_", " ")}
            </span>
          ))}
          {Object.entries(defDeltas).map(([k, v]) => (
            <span
              key={k}
              className={`rounded border px-2 py-0.5 font-mono text-[11px] font-semibold ${
                v > 0
                  ? "border-emerald-500/35 bg-emerald-500/12 text-emerald-300"
                  : "border-rose-500/35 bg-rose-500/12 text-rose-300"
              }`}
            >
              {v > 0 ? "+" : ""}
              {v} {k.replace("_rating", "").replace("_", " ")}
            </span>
          ))}
        </div>
      )}

      {/* Live PoB2 Resistance Cap Impact */}
      {comparison.resistance_impact.length > 0 && (
        <div className="rounded-lg border border-[#352022] bg-[#110809] p-2.5">
          <div className="mb-1.5 flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-wider text-[#b7a39c]">
            <Shield className="h-3 w-3 text-[#dfba78]" />
            Live PoB2 Resistance Cap Impact
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            {comparison.resistance_impact.map((r) => (
              <div
                key={r.element}
                className={`flex items-center justify-between rounded border px-2 py-1 font-mono text-[11px] ${
                  r.status === "drops_below_cap"
                    ? "border-rose-500/50 bg-rose-500/15 text-rose-200"
                    : r.status === "reaches_cap"
                    ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-200"
                    : "border-[#2a181a] bg-[#0b0607] text-[#d6c9bf]"
                }`}
              >
                <span>{r.label}</span>
                <span>
                  {r.current}% → <strong>{r.projected}%</strong>
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Warnings */}
      {comparison.warnings.length > 0 && (
        <div className="space-y-1">
          {comparison.warnings.map((w, i) => (
            <div
              key={i}
              className="flex items-center gap-1.5 rounded-md border border-rose-500/45 bg-rose-500/15 px-2.5 py-1.5 text-[11.5px] font-medium text-rose-200"
            >
              <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-rose-400" />
              <span>{w}</span>
            </div>
          ))}
        </div>
      )}

      {/* Candidate Key Mods */}
      {comparison.candidate.mods && comparison.candidate.mods.length > 0 && (
        <div className="max-h-28 overflow-y-auto rounded-lg border border-[#2a1719] bg-[#0c0607] px-2.5 py-2">
          <ul className="space-y-0.5 text-[11px] text-[#9eb4e8]">
            {comparison.candidate.mods.slice(0, 8).map((mod, idx) => (
              <li key={idx} className="leading-snug">
                {mod}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* "Equipped": update the session build without a PoB2 re-import */}
      {applied && (
        <div
          className="flex items-start gap-1.5 rounded-md border border-emerald-500/40 bg-emerald-500/10 px-2.5 py-1.5 text-[11.5px] leading-snug text-emerald-200"
          data-applied={applied.slot}
        >
          <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>
            Equipped as {applied.slot_label}
            {applied.replaced ? ` (replaced ${applied.replaced})` : ""}. This session&apos;s build
            now includes it as a local change.
          </span>
        </div>
      )}
      {canEquip && (
        <button
          type="button"
          disabled={isEquipping}
          onClick={onEquip}
          title="I equipped this item in game: update this session's build without re-importing from PoB2"
          className="flex w-full items-center justify-center gap-1.5 rounded-md border border-emerald-500/45 bg-emerald-500/15 px-3 py-2 text-xs font-semibold text-emerald-200 transition hover:bg-emerald-500/25 disabled:opacity-50"
        >
          {isEquipping ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <CheckCircle2 className="h-3.5 w-3.5" />
          )}
          Equipped
          <span className="font-normal text-emerald-300/80">
            · update my build ({comparison.matched_slot_label})
          </span>
        </button>
      )}
      {equipError && (
        <div className="rounded-md border border-rose-500/40 bg-rose-500/10 px-2.5 py-1.5 text-[11.5px] text-rose-200">
          {equipError}
        </div>
      )}

      {/* 1-Click Ask AI CTA */}
      <button
        type="button"
        onClick={onAskAI}
        disabled={askAIDisabled}
        className="disabled:opacity-50 flex w-full items-center justify-center gap-1.5 rounded-md border border-[#c94648] bg-gradient-to-b from-[#b83335] to-[#9e2a2b] px-3 py-2 text-xs font-semibold text-[#fff8f0] shadow transition hover:from-[#c93d3f] hover:to-[#ab2d2f]"
      >
        <Sparkles className="h-3.5 w-3.5" />
        Ask AI Strategist: Should I Equip This?
      </button>
    </div>
  );
}
