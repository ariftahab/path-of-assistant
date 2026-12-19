"use client";

import { useLayoutEffect, useRef, useState } from "react";
import { ItemRating, MobalyticsItem } from "@/lib/api";

const COLORS: Record<string, { backgroundColor: string; color: string }> = {
  Excellent: { backgroundColor: "#6fd584", color: "#04140a" },
  Good: { backgroundColor: "#b3c85c", color: "#111405" },
  OK: { backgroundColor: "#c8ad84", color: "#1d150a" },
  Weak: { backgroundColor: "#e08b4c", color: "#1f0f03" },
  "Very weak": { backgroundColor: "#e06666", color: "#1f0606" },
};

export function ratingColors(rating: string) {
  return COLORS[rating] ?? { backgroundColor: "#5a5a5a", color: "#f2f2f2" };
}

export const CARD_WIDTH = 360;
export const CARD_MARGIN = 8;

/** Next to the equipment board when there is room, so no item is covered; else next to the item. */
export function cardLeft(box: DOMRect, board?: DOMRect): number {
  const fits = (r: DOMRect) => r.right + 12 + CARD_WIDTH <= window.innerWidth - CARD_MARGIN;
  if (board && fits(board)) return board.right + 12;
  return fits(box) ? box.right + 12 : Math.max(CARD_MARGIN, box.left - CARD_WIDTH - 12);
}

/** An item's own mods and its rune mods, which older imports keep as "Rune: <name>" lines. */
function splitMods(item: MobalyticsItem) {
  const runeMods = item.rune_mods ?? [];
  const legacyRunes = item.modifiers.filter((m) => m.startsWith("Rune:")).map((m) => m.slice(5).trim());
  const left = [...runeMods];
  const own = item.modifiers.filter((m) => {
    if (m.startsWith("Rune:")) return false;
    const at = left.indexOf(m);
    if (at === -1) return true;
    left.splice(at, 1);
    return false;
  });
  return { own, runeMods, runes: item.runes?.length ? item.runes : legacyRunes };
}

interface ItemHoverCardProps {
  item: MobalyticsItem;
  rating?: ItemRating;
  box: DOMRect;
  board?: DOMRect;
}

/** Stats of the hovered item and, once rated, why it got its rating. */
export default function ItemHoverCard({ item, rating, box, board }: ItemHoverCardProps) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [top, setTop] = useState(box.top);

  useLayoutEffect(() => {
    const height = ref.current?.offsetHeight ?? 0;
    setTop(Math.max(CARD_MARGIN, Math.min(box.top, window.innerHeight - height - CARD_MARGIN)));
  }, [item, rating, box]);

  const { own, runeMods, runes } = splitMods(item);
  // The rating lists these again, with their tier
  const rated = new Set(rating?.mods.flatMap((m) => m.lines));
  const mods = own.filter((m) => !rated.has(m));

  return (
    <div
      ref={ref}
      role="tooltip"
      className="pointer-events-none fixed z-[60] space-y-2.5 rounded-lg border border-[#3a2a1a] bg-[#0a0708] p-3.5 text-[12px] leading-relaxed shadow-[0_18px_48px_rgba(0,0,0,0.82)]"
      style={{ left: cardLeft(box, board), top, width: CARD_WIDTH }}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className={`text-[13px] font-semibold ${item.is_unique ? "text-[#f29f4b]" : "text-[#f2de9b]"}`}>
            {item.name}
          </div>
          <div className="text-[#a5928c]">
            {item.slot_label} • {item.rarity}
          </div>
        </div>
        {rating?.rating && (
          <span className="shrink-0 rounded-full px-2 py-0.5 text-[11px] font-bold" style={ratingColors(rating.rating)}>
            {rating.rating}
          </span>
        )}
      </div>

      {item.stats.length > 0 && <Lines lines={item.stats} color="text-[#cfc3bc]" />}
      {mods.length > 0 && <Lines lines={mods} color="text-[#9ec4e6]" />}
      {(runes.length > 0 || runeMods.length > 0) && (
        <div className="text-[#c9a3e6]">
          {runes.length > 0 && <div>Runes: {runes.join(", ")}</div>}
          <Lines lines={runeMods} color="" />
        </div>
      )}
      {rating && <RatingDetails item={rating} />}
    </div>
  );
}

function Lines({ lines, color }: { lines: string[]; color: string }) {
  return (
    <div className={color}>
      {lines.map((line, i) => (
        <div key={i}>{line}</div>
      ))}
    </div>
  );
}

function RatingDetails({ item }: { item: ItemRating }) {
  return (
    <div className="space-y-2.5 border-t border-[#2c1d16] pt-2.5 text-[11px]">
      <div className="text-[#c3b092]">
        {item.reasons.map((reason) => (
          <div key={reason}>{reason}</div>
        ))}
      </div>

      {item.mods.length > 0 && (
        <div>
          {item.mods.map((mod, i) => (
            <div key={i} className="flex gap-2 text-[#e8dcc8]">
              <span
                className="w-16 shrink-0 font-bold"
                style={{ color: mod.type === "Prefix" ? "#e2b35c" : mod.type ? "#7fb6e6" : "#8a7a5a" }}
              >
                {mod.type ? `${mod.type} T${mod.tier}` : "No tier"}
              </span>
              <span>{mod.lines.join(" / ")}</span>
            </div>
          ))}
        </div>
      )}

      <div>
        <div className="font-bold text-[#e58a6a]">If removed (PoB2)</div>
        {item.impact === null ? (
          <div className="text-[#8a7a5a]">PoB2 could not calculate this</div>
        ) : item.impact.length === 0 ? (
          <div className="text-[#8a7a5a]">No change to the tracked stats</div>
        ) : (
          <div className="flex flex-wrap gap-x-3 text-[#a99577]">
            {item.impact.map((change) => (
              <span key={change.label}>
                {change.label}{" "}
                <span className={change.text.startsWith("-") ? "font-bold text-[#ef8f72]" : "font-bold text-[#86d996]"}>
                  {change.text}
                </span>
              </span>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
