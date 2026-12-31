"use client";

import { useState } from "react";
import { Check, Copy, Skull, Sparkles, Trash2 } from "lucide-react";
import { EndgameFinding, EndgameReport, OverlayComparisonResult } from "@/lib/api";
import { useI18n, useLocalizedGameTexts } from "@/lib/i18n";
import type { MessageKey, Vars } from "@/lib/translate";

const RED = "border-rose-500/45 bg-rose-500/15 text-rose-300";
const GOLD = "border-[#dfba78]/45 bg-[#dfba78]/15 text-[#f2d291]";
const GREEN = "border-emerald-500/45 bg-emerald-500/15 text-emerald-300";
const GREY = "border-zinc-500/40 bg-zinc-500/15 text-zinc-200";

const VERDICT_CLASS: Record<EndgameReport["verdict"], string> = {
  danger: RED,
  caution: GOLD,
  safe: GREEN,
  unknown: GREY,
  unidentified: GREY,
  info: GREY,
};

const LEVELS: { level: EndgameFinding["level"]; dot: string }[] = [
  { level: "danger", dot: "bg-rose-400" },
  { level: "caution", dot: "bg-[#f2d291]" },
  { level: "unknown", dot: "bg-zinc-400" },
  { level: "safe", dot: "bg-emerald-400" },
];

/** Copies a text for the stash's search box that hides the waystones this build should not run. */
function StashSearch({ search }: { search: NonNullable<EndgameReport["stash_search"]> }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState("");
  const options = (["danger", "caution"] as const).filter(
    (level) => search[level] && (level === "danger" || search.caution !== search.danger),
  );
  if (options.length === 0) return null;
  return (
    <div className="rounded-lg border border-[#352022] bg-[#110809] p-2.5" data-stash-search>
      <div className="text-[11px] font-semibold text-[#b7a39c]">{t("eg.search_title")}</div>
      <div className="mt-1.5 flex flex-wrap gap-1.5">
        {options.map((level) => (
          <button
            key={level}
            type="button"
            title={search[level]}
            onClick={() => navigator.clipboard.writeText(search[level]).then(() => setCopied(level), () => setCopied(""))}
            className="inline-flex items-center gap-1.5 rounded border border-[#5c4527] bg-[#18110a] px-2 py-1 text-[11.5px] text-[#dfba78] transition hover:border-[#dfba78]"
          >
            {copied === level ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
            {t(copied === level ? "eg.search_copied" : `eg.search_${level}`)}
          </button>
        ))}
      </div>
      <div className="mt-1.5 text-[11px] leading-snug text-[#a69590]">{t("eg.search_hint")}</div>
    </div>
  );
}

interface EndgameCardProps {
  comparison: OverlayComparisonResult;
  report: EndgameReport;
  onClear?: () => void;
  onAskAI: () => void;
  askAIDisabled?: boolean;
}

/** A waystone, tablet, trial key, relic or boss key judged for the loaded build. */
export default function EndgameCard({ comparison, report, onClear, onAskAI, askAIDisabled = false }: EndgameCardProps) {
  const { lang, t, ts } = useI18n();
  const { candidate } = comparison;
  const { locName, locStat } = useLocalizedGameTexts(
    [candidate.name, candidate.base_type, ...[...report.mods, ...report.issues].flatMap((f) => f.vars.names ?? [])].filter(
      (name): name is string => Boolean(name)
    ),
    [...report.mods.map((mod) => mod.text ?? ""), ...report.facts]
  );

  const reason = (finding: Pick<EndgameFinding, "reason" | "vars">) => {
    if (!finding.reason) return "";
    const { elements, names } = finding.vars;
    const vars: Vars = {};
    for (const [key, value] of Object.entries(finding.vars)) if (typeof value === "number") vars[key] = value;
    if (elements) vars.elements = elements.map((e) => ts(e.charAt(0).toUpperCase() + e.slice(1))).join(", ");
    if (names) vars.names = names.map(locName).join(", ");
    return t(`eg.r_${finding.reason}` as MessageKey, vars);
  };
  const hitType = (type: string) => (type === "physical" ? t("eg.physical") : ts(type.charAt(0).toUpperCase() + type.slice(1)));
  // Something to use, not to run: no danger to judge
  const use = report.kind === "wombgift" || report.kind === "emotion" ? report.kind : null;
  const rewards = report.mods.filter((mod) => mod.level === "reward");
  const statuses = report.statuses.map((status) => locStat(status));

  return (
    <div className="space-y-2.5" data-endgame={report.verdict}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        {/* Without a build "info" says nothing: the notice below does */}
        <span
          className={
            use || (report.verdict === "info" && !report.has_build)
              ? "hidden"
              : `rounded border px-2 py-0.5 text-[11.5px] font-bold ${VERDICT_CLASS[report.verdict]}`
          }
        >
          {t(`eg.${report.verdict}`)}
        </span>
        {onClear && (
          <button
            type="button"
            onClick={onClear}
            title={t("cmp.clear_tip")}
            className="ml-auto inline-flex items-center gap-1 rounded border border-[#3a2224] bg-[#140a0b] px-1.5 py-0.5 text-[10.5px] text-[#b49f99] transition hover:border-rose-500/50 hover:text-rose-200"
          >
            <Trash2 className="h-3 w-3" />
            {t("common.clear")}
          </button>
        )}
      </div>

      <div className="rounded-lg border border-[#3d2324] bg-[#110809] p-3">
        <div className="font-serif text-sm font-semibold text-[#f2d079]">{locName(candidate.name || candidate.base_type || "")}</div>
        {candidate.base_type && candidate.base_type !== candidate.name && (
          <div className="text-[11px] text-[#a69590]">{locName(candidate.base_type)}</div>
        )}
        {report.boss && (
          <div className="mt-1.5 flex items-center gap-1.5 text-[12px] text-[#e6c98f]">
            <Skull className="h-3.5 w-3.5 shrink-0" />
            {report.boss}
          </div>
        )}
        {(report.area_level || report.facts.length > 0 || statuses.length > 0) && (
          <ul className="mt-2 space-y-0.5 border-t border-[#261416] pt-1.5 text-[11px] text-[#a69590]">
            {report.kind === "waystone" && report.area_level && <li>{t("eg.monster_level", { n: report.area_level })}</li>}
            {report.facts.map((fact, idx) => (
              <li key={idx}>{locStat(fact)}</li>
            ))}
            {statuses.length > 0 && <li className="text-rose-300">{statuses.join(" · ")}</li>}
          </ul>
        )}
      </div>

      {report.note && <div className="px-1 text-[12px] leading-snug text-[#efe6da]">{reason(report.note)}</div>}

      {!report.has_build && !use && (
        <div className="rounded-md border border-amber-400/30 bg-amber-500/10 px-2.5 py-1.5 text-[11.5px] leading-snug text-amber-200">
          {t("eg.no_build")}
        </div>
      )}

      {report.issues.length > 0 && (
        <div className="rounded-lg border border-[#352022] bg-[#110809] p-2.5">
          <div className="text-[11px] font-semibold text-[#b7a39c]">{t("eg.your_build")}</div>
          <ul className="mt-1.5 space-y-1.5 text-[11.5px] leading-snug text-[#d6c9bf]">
            {report.issues.map((issue, idx) => (
              <li key={idx} className="flex items-start gap-2">
                <span
                  className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${issue.level === "danger" ? "bg-rose-400" : "bg-[#f2d291]"}`}
                />
                <span>{reason(issue)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {report.combined && (
        <div className="rounded-lg border border-[#352022] bg-[#110809] p-2.5" data-combined={report.combined.level}>
          <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[#b7a39c]">
            <span className={`h-2 w-2 rounded-full ${LEVELS.find((l) => l.level === report.combined?.level)?.dot}`} />
            {t("eg.combined")}
          </div>
          <div className="mt-1.5 text-[12px] leading-snug text-[#efe6da]">
            {t("eg.combined_loss", { type: hitType(report.combined.type), n: report.combined.pct })}
          </div>
          <ul className="mt-1 grid grid-cols-[repeat(auto-fit,minmax(170px,1fr))] gap-x-4 gap-y-0.5 text-[11.5px] tabular-nums text-[#d6c9bf]">
            {report.combined.hits.map((hit) => (
              <li key={hit.type} className="flex justify-between gap-2">
                <span>{hitType(hit.type)}</span>
                <span>
                  {hit.before.toLocaleString(lang)} → {hit.after.toLocaleString(lang)}
                </span>
              </li>
            ))}
          </ul>
          <div className="mt-1 text-[11px] leading-snug text-[#a69590]">{t("eg.combined_note")}</div>
        </div>
      )}

      {LEVELS.map(({ level, dot }) => {
        const mods = report.mods.filter((mod) => mod.level === level);
        if (mods.length === 0) return null;
        return (
          <div key={level} className="rounded-lg border border-[#352022] bg-[#110809] p-2.5" data-level={level}>
            <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[#b7a39c]">
              <span className={`h-2 w-2 rounded-full ${dot}`} />
              {t(`eg.mods_${level}` as MessageKey)}
            </div>
            <ul className="mt-1.5 space-y-1.5">
              {mods.map((mod, idx) => (
                <li key={idx} className="text-[12px] leading-snug text-[#efe6da]">
                  {locStat(mod.text ?? "")}
                  {mod.reason && <span className="block text-[11px] text-[#a69590]">{reason(mod)}</span>}
                </li>
              ))}
            </ul>
          </div>
        );
      })}

      {rewards.length > 0 && (
        <div className="px-1 text-[11px] leading-snug text-[#9eb4e8]" data-level="reward">
          <span className="font-semibold">{t("eg.rewards")}</span> {rewards.map((mod) => locStat(mod.text ?? "")).join(" · ")}
        </div>
      )}

      {report.stash_search && <StashSearch search={report.stash_search} />}

      <button
        type="button"
        onClick={onAskAI}
        disabled={askAIDisabled}
        className="flex w-full items-center justify-center gap-1.5 rounded-md border border-[#c94648] bg-gradient-to-b from-[#b83335] to-[#9e2a2b] px-3 py-2 text-xs font-semibold text-[#fff8f0] shadow transition hover:from-[#c93d3f] hover:to-[#ab2d2f] disabled:opacity-50"
      >
        <Sparkles className="h-3.5 w-3.5" />
        {t(use ? `eg.ask_${use}` : "eg.ask_ai")}
      </button>
    </div>
  );
}
