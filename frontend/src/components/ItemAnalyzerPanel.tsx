"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Clipboard, Loader2, RefreshCw, Upload } from "lucide-react";
import {
  ItemAnalyzerAffix,
  ItemAnalyzerDetails,
  ItemAnalyzerItem,
  ItemAnalyzerResponse,
  ItemAnalyzerTarget,
  MobalyticsBuild,
  analyzeSessionItems,
} from "@/lib/api";
import EndgameGuidePanel from "./EndgameGuidePanel";
import { ImpactText, LookForBlocks, ratingStyle } from "./ItemRatingPopover";

interface ItemAnalyzerPanelProps {
  sessionId: string | null;
  loadedBuild: MobalyticsBuild | null;
  analyzerTarget: ItemAnalyzerTarget | null;
  onManageTarget: () => void;
}

const RATING_LEGEND: [string, string][] = [
  ["Excellent", "#7fe093"],
  ["Good", "#c9da6e"],
  ["OK", "#d7c3a6"],
  ["Weak", "#f0a35c"],
  ["Very weak", "#f28b8b"],
  ["Not active", "#9a9a9a"],
];

function formatNumber(value: number | undefined, digits = 0): string {
  if (value == null || !Number.isFinite(value)) return "--";
  return value.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function signedNumber(value: number, digits = 0): string {
  if (!Number.isFinite(value)) return "--";
  const abs = Math.abs(value) < 0.0005 ? 0 : value;
  const text = formatNumber(Math.abs(abs), digits);
  return abs < 0 ? `-${text}` : `+${text}`;
}

function Chip({ label, value }: { label: string; value: string }) {
  return (
    <span className="whitespace-nowrap">
      <span className="text-[#8a7a5a]">{label}</span>{" "}
      <span className="font-semibold text-white">{value}</span>
    </span>
  );
}

function DetailsColumn({ item }: { item: ItemAnalyzerItem }) {
  const d: ItemAnalyzerDetails = item.details;
  const chips: [string, string][] = [];
  if (d.item_level) chips.push(["Item Level", d.item_level]);
  if (d.level_req) chips.push(["Req", d.level_req]);
  if (d.quality && d.quality !== "0") chips.push(["Quality", d.quality]);
  for (const key of ["Armour", "Evasion Rating", "Evasion", "Energy Shield", "Ward", "Charm Slots"]) {
    if (d.props?.[key]) chips.push([key, d.props[key]]);
  }
  const hasSockets = Boolean(d.sockets) || (d.runes?.length ?? 0) > 0;
  const rarity = (item.rarity || d.rarity || "").toUpperCase();

  const affixRows = item.affixes ?? [];

  return (
    <div className="rounded border border-[#262626] bg-[#090909] p-2.5">
      <div className="text-[10px] font-semibold uppercase tracking-wide text-[#8a7a5a]">
        {item.slot}
      </div>
      <div className="mt-0.5 text-base font-bold leading-tight text-white">{item.short_name}</div>
      <div className="mt-0.5 text-[11px] text-[#8a7a5a]">
        {[item.base, item.rarity?.toLowerCase(), item.ilvl ? `ilvl ${item.ilvl}` : ""]
          .filter(Boolean)
          .join("  -  ")}
      </div>

      <div className="mt-2 space-y-1 text-[11px]">
        {chips.length > 0 && (
          <div className="flex flex-wrap gap-x-3 gap-y-1">
            {chips.map(([label, value]) => (
              <Chip key={label} label={label} value={value} />
            ))}
          </div>
        )}
        {hasSockets && (
          <div className="flex flex-wrap gap-x-3 gap-y-1">
            {d.sockets && <Chip label="Sockets" value={d.sockets} />}
            {(d.runes?.length ?? 0) > 0 && (
              <span>
                <span className="text-[#8a7a5a]">Runes</span>{" "}
                <span className="font-semibold text-[#b8cde0]">{d.runes.join(", ")}</span>
              </span>
            )}
          </div>
        )}
        {d.corrupted && (
          <div className="text-[10px] font-bold text-[#e06666]">CORRUPTED</div>
        )}
        {(d.implicits?.length ?? 0) > 0 && (
          <div>
            <div className="text-[10px] font-bold text-[#b58ac9]">IMPLICIT / RUNE</div>
            {d.implicits.map((line, idx) => (
              <div key={idx} className="flex gap-1.5 text-[#d8c6e6]">
                <span className="text-[#b58ac9]">◆</span>
                <span>{line}</span>
              </div>
            ))}
          </div>
        )}

        {rarity === "UNIQUE" ? (
          (d.explicits?.length ?? 0) > 0 && (
            <div>
              <div className="text-[10px] font-bold text-[#e0a06a]">UNIQUE MODS</div>
              {d.explicits.map((line, idx) => (
                <div key={idx} className="flex gap-1.5 text-[#e8dcc8]">
                  <span className="text-[#e0a06a]">◆</span>
                  <span>{line}</span>
                </div>
              ))}
            </div>
          )
        ) : affixRows.length > 0 ? (
          <div>
            <div className="text-[10px] font-bold text-[#c9a96a]">PREFIXES / SUFFIXES</div>
            {affixRows.map((affix: ItemAnalyzerAffix, idx: number) => {
              const first = affix.lines?.[0] ?? "";
              const extra = affix.lines?.slice(1) ?? [];
              if (affix.type === "Prefix" || affix.type === "Suffix") {
                const typeColor = affix.type === "Prefix" ? "#e2b35c" : "#7fb6e6";
                return (
                  <div key={idx}>
                    <div className="flex flex-wrap items-baseline gap-x-2 text-[11px] text-[#e8dcc8]">
                      <span className="text-[10px] font-bold" style={{ color: typeColor }}>
                        {affix.type.toUpperCase()}
                      </span>
                      {affix.affix && (
                        <span className="italic text-[#a99577]">{affix.affix}</span>
                      )}
                      <span className="font-bold text-[#f2d27c]">
                        {affix.tier != null ? `T${affix.tier}` : "T?"}
                      </span>
                      <span>{first}</span>
                    </div>
                    {extra.map((line, j) => (
                      <div key={j} className="pl-6 text-[11px] text-[#e8dcc8]">
                        {line}
                      </div>
                    ))}
                  </div>
                );
              }
              return (
                <div key={idx} className="text-[11px] text-[#c9bfae]">
                  <span className="text-[10px] font-bold text-[#9a9a9a]">EXPLICIT</span>{" "}
                  {first}
                </div>
              );
            })}
          </div>
        ) : (d.explicits?.length ?? 0) === 0 ? (
          <div className="text-[#8a7a5a]">No explicit mods</div>
        ) : null}
      </div>
    </div>
  );
}

function ItemCard({ item }: { item: ItemAnalyzerItem }) {
  const style = ratingStyle(item.rating);
  const cardTint = item.rating === "Excellent" ? "#0c140d"
    : item.rating === "Good" ? "#13150b"
    : item.rating === "OK" ? "#15130f"
    : item.rating === "Weak" ? "#18110c"
    : item.rating === "Very weak" ? "#1b0d0d" : "#111111";
  const cardBorder = item.rating === "Excellent" ? "#265c36"
    : item.rating === "Good" ? "#505b26"
    : item.rating === "OK" ? "#554a36"
    : item.rating === "Weak" ? "#6b4225"
    : item.rating === "Very weak" ? "#6b2a2a" : "#3a3a3a";
  return (
    <div
      className="flex overflow-hidden rounded-md border"
      style={{ backgroundColor: cardTint, borderColor: cardBorder }}
    >
      <div className="w-1.5 shrink-0" style={{ backgroundColor: style.badgeBg }} />
      <div className="grid flex-1 gap-3 p-3 md:grid-cols-[11fr_9fr]">
        <DetailsColumn item={item} />
        <div className="flex flex-col gap-2">
          <div className="flex justify-end">
            <span
              className="rounded-full px-2.5 py-0.5 text-[11px] font-bold"
              style={{ backgroundColor: style.badgeBg, color: style.badgeFg }}
            >
              {item.rating}
            </span>
          </div>
          <LookForBlocks
            blocks={item.look_for_blocks}
            fallbackText={item.look_for}
            compact
          />
          <div className="text-[11px] leading-relaxed">
            <span className="mr-2 text-[10px] font-bold text-[#b39a6b]">WHY</span>
            <span className="text-[#c3b092]">{item.reason}</span>
          </div>
          <ImpactText text={item.impact} />
        </div>
      </div>
    </div>
  );
}

function StatCard({ title, value, sub }: { title: string; value: string; sub: string }) {
  return (
    <div className="rounded-md border border-[#303030] bg-[#0b0b0b] px-2.5 py-2">
      <div className="text-[10px] font-semibold uppercase tracking-wide text-[#8a7a5a]">{title}</div>
      <div className="mt-0.5 text-lg font-bold leading-tight text-white">{value}</div>
      <div className="mt-0.5 text-[10px] leading-snug text-[#8a7a5a]">{sub}</div>
    </div>
  );
}

function Snapshot({ data }: { data: ItemAnalyzerResponse }) {
  const num = (key: string) => {
    const value = data.base?.[key];
    return typeof value === "number" ? value : 0;
  };
  const ms = data.main_skill?.name || "?";
  const penalty = data.res_penalty;
  const offset = -penalty;
  const fire = num("FireResist");
  const cold = num("ColdResist");
  const lightning = num("LightningResist");
  const manaRegen = num("ManaRegen");
  const manaDrain = num("ManaPerSecondCost");

  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-6">
      <StatCard
        title="DPS"
        value={formatNumber(num("CombinedDPS"), 1)}
        sub={`${ms} combined`}
      />
      <StatCard
        title="Life"
        value={formatNumber(num("Life"), 0)}
        sub={`regen ${formatNumber(num("LifeRegen"), 1)}/s`}
      />
      <StatCard
        title="Mana"
        value={formatNumber(num("Mana"), 0)}
        sub={`regen ${formatNumber(manaRegen, 1)}/s  -  drain ${formatNumber(manaDrain, 1)}/s`}
      />
      <StatCard
        title="Spirit"
        value={formatNumber(num("Spirit"), 0)}
        sub={`${formatNumber(num("SpiritUnreserved"), 0)} unreserved`}
      />
      <StatCard
        title="Armour"
        value={formatNumber(num("Armour"), 0)}
        sub={`${formatNumber(num("PhysicalDamageReduction"), 0)}% phys reduction`}
      />
      <StatCard
        title={`Resists (PoB2 ${signedNumber(penalty, 0)}%)`}
        value={`${signedNumber(fire)} / ${signedNumber(cold)} / ${signedNumber(lightning)}`}
        sub={`gear totals ${signedNumber(fire + offset)} / ${signedNumber(cold + offset)} / ${signedNumber(lightning + offset)}`}
      />
    </div>
  );
}

export default function ItemAnalyzerPanel({
  sessionId,
  loadedBuild,
  analyzerTarget,
  onManageTarget,
}: ItemAnalyzerPanelProps) {
  const [data, setData] = useState<ItemAnalyzerResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<"audit" | "endgame">("audit");
  const [copied, setCopied] = useState(false);
  const requestRef = useRef(0);

  const fetchAudit = useCallback(async () => {
    if (!analyzerTarget || !sessionId) {
      requestRef.current++;
      setData(null);
      setError(null);
      setLoading(false);
      return;
    }
    const requestId = ++requestRef.current;
    setLoading(true);
    setError(null);
    try {
      const res = await analyzeSessionItems(sessionId);
      if (requestId !== requestRef.current) return;
      setData(res);
    } catch (err) {
      if (requestId !== requestRef.current) return;
      setData(null);
      setError(err instanceof Error ? err.message : "Item Analyzer failed.");
    } finally {
      if (requestId === requestRef.current) setLoading(false);
    }
  }, [sessionId, analyzerTarget]);

  useEffect(() => {
    setData(null);
    setError(null);
    setCopied(false);
    void fetchAudit();
  }, [fetchAudit, loadedBuild]);

  const copyReport = async () => {
    if (!data?.report) return;
    try {
      await navigator.clipboard.writeText(data.report);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  const character = data?.character;
  const subtitle = character
    ? [
        character.title || character.class_name || "PoB2 Character",
        character.ascendancy || character.class_name,
        character.level ? `level ${character.level}` : "",
      ]
        .filter(Boolean)
        .join("  -  ")
    : loadedBuild?.title || "";
  const targetStage =
    analyzerTarget?.stages.find((s) => s.id === analyzerTarget.selected_stage_id) ||
    analyzerTarget?.stages[0];
  const targetLabel = analyzerTarget
    ? `${analyzerTarget.name}${targetStage ? ` · ${targetStage.name}` : ""}`
    : "";

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex flex-wrap items-center gap-2 border-b border-[#241113] px-4 py-2">
        <span className="font-display text-xs font-bold tracking-wider text-[#d7c3a6]">
          ITEM ANALYZER
        </span>
        {subtitle && <span className="truncate text-[11px] text-[#8a7a5a]">{subtitle}</span>}
        <div className="ml-auto flex items-center gap-1.5">
          <button
            type="button"
            onClick={onManageTarget}
            className="inline-flex max-w-[260px] items-center gap-1.5 rounded border border-[#5c4527]/80 bg-[#18110a] px-2.5 py-1 text-[11px] font-medium text-[#dfba78] transition hover:border-[#dfba78]"
            title={analyzerTarget ? targetLabel : "Upload a .build or Mobalytics .zip target"}
          >
            <Upload className="h-3.5 w-3.5 shrink-0 text-[#dfba78]" />
            <span className="truncate">
              {analyzerTarget ? targetLabel : "Upload target (.build / .zip)"}
            </span>
          </button>
          <button
            type="button"
            onClick={() => void fetchAudit()}
            disabled={loading || !analyzerTarget}
            className="inline-flex items-center gap-1.5 rounded border border-[#4a2225] bg-[#190e10] px-2.5 py-1 text-[11px] font-medium text-[#f3dca4] transition hover:border-[#dfba78] disabled:opacity-50"
          >
            {loading ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-[#dfba78]" />
            ) : (
              <RefreshCw className="h-3.5 w-3.5 text-[#dfba78]" />
            )}
            Run audit
          </button>
          <button
            type="button"
            onClick={() => void copyReport()}
            disabled={!data?.report}
            className="inline-flex items-center gap-1.5 rounded border border-[#4a2225] bg-[#190e10] px-2.5 py-1 text-[11px] font-medium text-[#f3dca4] transition hover:border-[#dfba78] disabled:opacity-40"
            title="Copy the Markdown audit report"
          >
            <Clipboard className="h-3.5 w-3.5 text-[#dfba78]" />
            {copied ? "Copied" : "Copy report"}
          </button>
        </div>
      </div>

      <div className="flex items-center gap-1.5 border-b border-[#241113] bg-[#0c0709]/85 px-4 py-1.5">
        {(
          [
            ["audit", "Target Audit"],
            ["endgame", "Endgame"],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => setTab(id)}
            className={`rounded border px-2.5 py-1 text-[11px] font-medium transition ${
              tab === id
                ? "border-[#554a36] bg-[#14120d] text-[#d7c3a6]"
                : "border-transparent text-[#8a7a5a] hover:text-[#f3e9dc]"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === "endgame" ? (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <EndgameGuidePanel />
        </div>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
          {!analyzerTarget ? (
            <div className="mx-auto mt-8 max-w-xl rounded border border-[#3a1e20] bg-[#0d0809] px-5 py-5 text-xs leading-relaxed text-[#b8a5a1]">
              <div className="font-display text-sm font-semibold text-[#f3d9a8]">
                Set your build target first
              </div>
              <p className="mt-2">
                Upload a <strong className="text-[#dfba78]">.build</strong> exported from your build
                planner (poe-vault / PoE.ninja) or a{" "}
                <strong className="text-[#dfba78]">Mobalytics .zip</strong> with stage files. The
                analyzer will extract each slot&apos;s base hints, stat priorities and notes, then rate
                your imported PoB2 gear against them.
              </p>
              <button
                type="button"
                onClick={onManageTarget}
                className="mt-4 inline-flex items-center gap-1.5 rounded border border-[#7a5828] bg-[#1e130b] px-3.5 py-2 text-xs font-semibold text-[#f3dca4] transition hover:border-[#dfba78]"
              >
                <Upload className="h-4 w-4" />
                Upload build target
              </button>
            </div>
          ) : loading && !data ? (
            <div className="flex h-full flex-col items-center justify-center gap-2 text-xs text-[#8a7a5a]">
              <Loader2 className="h-5 w-5 animate-spin text-[#dfba78]" />
              Running PoB2 item audit against your target...
            </div>
          ) : error ? (
            <div className="mx-auto mt-8 max-w-xl rounded border border-[#8f2929]/60 bg-[#240d0f] px-4 py-3 text-xs leading-relaxed text-[#f2a7a7]">
              <div className="font-semibold">Item Analyzer could not run</div>
              <div className="mt-1">{error}</div>
            </div>
          ) : data ? (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-[#8a7a5a]">
                <span>
                  PoB2 audit {data.generated_at}  -  main skill: {data.main_skill?.name || "?"}  -{" "}
                  {data.items.length} items rated
                </span>
                {data.target && (
                  <span className="rounded border border-[#3a2a1a] bg-[#120d09] px-1.5 py-0.5 text-[10px] text-[#dfba78]">
                    Target: {data.target.stage_name || data.target.name}
                    {data.target.source === "mobalytics_zip" ? " (Mobalytics zip)" : " (.build)"}
                  </span>
                )}
              </div>
              <Snapshot data={data} />

              {(data.missing_target_slots?.length ?? 0) > 0 && (
                <div className="rounded border border-[#5c3b1f] bg-[#140d08] px-3 py-2 text-[11px]">
                  <div className="font-bold uppercase tracking-wide text-[#e2b35c]">
                    Target weapon slots not equipped
                  </div>
                  <div className="mt-1 space-y-1">
                    {data.missing_target_slots!.map((slot) => {
                      const want = slot.unique_name || slot.base_hint || slot.slot_key;
                      const prios = (slot.priorities || [])
                        .map((p) => `${p.rank}. ${p.text}`)
                        .join("; ");
                      return (
                        <div key={slot.slot_key} className="text-[#c3b092]">
                          <span className="font-semibold text-[#f3e9dc]">{slot.slot_label}</span>:{" "}
                          <span className="text-[#dfba78]">{want}</span>
                          {prios && <span className="text-[#8a7a5a]"> — {prios}</span>}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <div className="font-display text-xs font-bold tracking-wide text-[#d7c3a6]">
                  ITEM RATINGS &amp; MODIFIERS TO LOOK FOR
                </div>
                <div className="flex flex-wrap gap-2 text-[10px] font-semibold">
                  {RATING_LEGEND.map(([label, color]) => (
                    <span key={label} style={{ color }}>
                      {label}
                    </span>
                  ))}
                </div>
              </div>

              <div className="space-y-2">
                {data.items.map((item, idx) => (
                  <ItemCard key={`${item.slot}-${item.name}-${idx}`} item={item} />
                ))}
              </div>

              <div className="pt-1 text-[10px] leading-relaxed text-[#8a7a5a]">
                LOOK FOR uses your uploaded target first, then your PoB2 build needs, then general
                guidance with cited sources. Refresh PoB2 after gear changes, then press Run audit.
                DPS is PoB2&apos;s selected skill; resists use your PoB2 config resistance penalty.
              </div>
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}
