"use client";

import { ReactNode, useEffect, useState } from "react";
import { ExternalLink, Loader2 } from "lucide-react";
import { EndgameGuide, getEndgameGuide } from "@/lib/api";

const ROLE_COLORS: Record<string, string> = {
  "MAIN DAMAGE": "#86d996",
  BOSSING: "#e58a6a",
  OVERGROW: "#7fd0e8",
  "AURA (SCEPTRE)": "#b58ac9",
  MOBILITY: "#e2b35c",
  "SPIRIT BUFF": "#f0a35c",
};

function Bullets({
  items,
  mark = "◆",
  color = "#7fd0e8",
  textColor = "#d7c3a6",
  boxed = false,
}: {
  items: string[];
  mark?: string;
  color?: string;
  textColor?: string;
  boxed?: boolean;
}) {
  return (
    <div className="space-y-1.5 text-xs leading-relaxed">
      {items.map((item, i) => (
        <div key={i} className="flex gap-2">
          <span className="mt-0.5 shrink-0 font-bold" style={{ color }}>
            {boxed ? "☐" : mark}
          </span>
          <span style={{ color: textColor }}>{item}</span>
        </div>
      ))}
    </div>
  );
}

function SectionTitle({ children, color = "#e2b35c" }: { children: string; color?: string }) {
  return (
    <div className="font-display text-sm font-bold tracking-wide" style={{ color }}>
      {children.toUpperCase()}
    </div>
  );
}

function Card({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={`rounded-md border border-[#303030] bg-[#0b0b0b] p-3 ${className}`}>
      {children}
    </div>
  );
}

export default function EndgameGuidePanel() {
  const [data, setData] = useState<EndgameGuide | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getEndgameGuide()
      .then((guide) => {
        if (!cancelled) setData(guide);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load the endgame guide.");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (error) {
    return (
      <div className="m-4 rounded border border-[#8f2929]/60 bg-[#240d0f] px-3 py-2 text-xs text-[#f2a7a7]">
        {error}
      </div>
    );
  }
  if (!data) {
    return (
      <div className="flex h-full items-center justify-center gap-2 text-xs text-[#8a7a5a]">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading endgame guide...
      </div>
    );
  }

  return (
    <div className="space-y-3 p-4">
      {/* Header */}
      <Card className="border-[#2e2b25] bg-[#0e0d0b]">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="text-base font-bold text-white">ENDGAME TARGET: {data.title}</div>
            <div className="mt-1 text-[11px] text-[#8a7a5a]">
              {data.class} · Level {data.level} · poe-vault Rage Totems Shaman Endgame Build · poe.ninja:{" "}
              {data.build_name}
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <a
              href={data.guide_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 rounded border border-[#5c4527] bg-[#18110a] px-3 py-1.5 text-xs font-medium text-[#dfba78] transition hover:border-[#dfba78]"
            >
              Open guide <ExternalLink className="h-3.5 w-3.5" />
            </a>
            <a
              href={data.poe_ninja_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 rounded border border-[#5c4527] bg-[#18110a] px-3 py-1.5 text-xs font-medium text-[#dfba78] transition hover:border-[#dfba78]"
            >
              Open poe.ninja <ExternalLink className="h-3.5 w-3.5" />
            </a>
          </div>
        </div>
        <p className="mt-2 text-[11px] leading-relaxed text-[#8a7a5a]">
          Gear priorities, gem links, sockets/runes, checklist and warnings come from the poe-vault Rage
          Totems Shaman endgame guide. Passives and the target build come from the supplied poe.ninja
          build.
        </p>
      </Card>

      {/* Summary cards */}
      {data.summary_cards?.length > 0 && (
        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
          {data.summary_cards.map((c, i) => (
            <div key={i} className="rounded-md border border-[#2e2b25] bg-[#0e0d0b] px-3 py-2">
              <div className="text-[10px] font-semibold text-[#8a7a5a]">{c.title}</div>
              <div className="mt-0.5 text-sm font-bold text-white">{c.value}</div>
              <div className="text-[11px] text-[#8a7a5a]">{c.sub}</div>
            </div>
          ))}
        </div>
      )}

      {/* How it works */}
      <Card>
        <SectionTitle>How the build works</SectionTitle>
        <div className="mt-2">
          <Bullets items={data.mechanics} />
        </div>
        <div className="mt-3 text-[11px] font-bold text-[#e2b35c]">ROTATION</div>
        <div className="mt-1.5">
          <Bullets items={data.rotation} mark="▸" color="#e2b35c" />
        </div>
        <div className="mt-3 text-[11px] font-bold text-[#e2b35c]">KEY TIPS</div>
        <div className="mt-1.5">
          <Bullets items={data.tips} color="#e58a6a" />
        </div>
      </Card>

      {/* Gems */}
      <SectionTitle>Gems and links</SectionTitle>
      <div className="grid gap-2 md:grid-cols-2">
        {data.gems.map((g, i) => {
          const rc = ROLE_COLORS[g.role] || "#7fd0e8";
          return (
            <Card key={i} className="flex flex-col gap-1.5">
              <div className="flex items-start gap-2">
                <span
                  className="shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-bold"
                  style={{ color: rc, borderColor: rc }}
                >
                  {g.role}
                </span>
                <span className="text-sm font-bold text-white">{g.name}</span>
              </div>
              <div>
                <div className="text-[10px] font-bold text-[#8a7a5a]">SUPPORTS (PRIORITY ORDER)</div>
                <div className="mt-0.5 text-xs font-semibold text-[#7fd0e8]">
                  {g.supports?.length ? g.supports.join("  +  ") : "no support gems"}
                </div>
              </div>
              {g.note && <div className="text-[11px] leading-relaxed text-[#a99577]">{g.note}</div>}
            </Card>
          );
        })}
      </div>

      {/* Passives */}
      <Card>
        <SectionTitle>Passive target</SectionTitle>
        <div className="mt-2 text-xs">
          <span className="font-bold text-[#e2b35c]">KEYSTONES </span>
          <span className="font-semibold text-white">{data.keystones.join(", ")}</span>
        </div>
        <div className="mt-2 text-xs leading-relaxed">
          <span className="font-bold text-[#e2b35c]">KEY NOTABLES </span>
          <span className="text-[#d7c3a6]">{data.notables.join(" · ")}</span>
        </div>
        <p className="mt-2 text-[11px] leading-relaxed text-[#8a7a5a]">
          Ascendancy order: Sacred Flow &gt; Reactive Growth &gt; Avatar of Evolution &gt; Wisdom of the
          Maji (all four needed).
        </p>
      </Card>

      {/* Gear priorities */}
      <SectionTitle>Gear priorities (endgame guide)</SectionTitle>
      <div className="space-y-2">
        {data.gear.map((g, i) => (
          <div key={i} className="flex overflow-hidden rounded-md border border-[#303030] bg-[#0b0b0b]">
            <div className="w-1 shrink-0 bg-[#e2b35c]" />
            <div className="grid flex-1 gap-3 p-3 lg:grid-cols-[11fr_9fr]">
              <div className="rounded border border-[#262626] bg-[#090909] p-2.5">
                <div className="text-[11px] font-bold text-[#e2b35c]">{g.slot.toUpperCase()}</div>
                <div className="mt-0.5 text-xs font-semibold text-[#7fd0e8]">{g.base}</div>
                <div className="mt-2 text-[10px] font-bold text-[#e2b35c]">AFFIX PRIORITY</div>
                <div className="mt-1 space-y-1 text-xs text-[#e8dcc8]">
                  {g.affixes.map((aff, j) => {
                    const m = aff.match(/^(\d+)\.\s*(.*)$/);
                    return (
                      <div key={j} className="flex gap-2">
                        {m ? (
                          <>
                            <span className="font-bold text-[#e2b35c]">{m[1]}</span>
                            <span>{m[2]}</span>
                          </>
                        ) : (
                          <>
                            <span className="font-bold text-[#7fd0e8]">◆</span>
                            <span>{aff}</span>
                          </>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
              <div>
                <div className="text-[10px] font-bold text-[#e58a6a]">NOTES / SOCKETS</div>
                <div className="mt-1 text-xs leading-relaxed text-[#c3b092]">{g.notes}</div>
              </div>
            </div>
          </div>
        ))}
      </div>

      {/* Flasks / charms */}
      <Card>
        <SectionTitle>Flasks and charms</SectionTitle>
        <div className="mt-2">
          <Bullets items={data.flasks_charms} />
        </div>
      </Card>

      {/* Checklist */}
      <Card>
        <SectionTitle>Endgame checklist</SectionTitle>
        <div className="mt-2">
          <Bullets items={data.endgame_checks} color="#e2b35c" boxed />
        </div>
      </Card>

      {/* Warnings */}
      <Card>
        <SectionTitle color="#e06666">Common mistakes</SectionTitle>
        <div className="mt-2">
          <Bullets items={data.common_mistakes} color="#e06666" />
        </div>
        <div className="mt-3">
          <SectionTitle color="#e58a6a">Waystone modifiers to avoid</SectionTitle>
        </div>
        <div className="mt-2">
          <Bullets items={data.waystone_avoid} mark="▸" color="#e58a6a" />
        </div>
      </Card>
    </div>
  );
}
