"use client";

import { useLayoutEffect, useRef, useState } from "react";
import { ItemAnalyzerItem } from "@/lib/api";

const RATING_STYLES: Record<
  string,
  { fg: string; badgeBg: string; badgeFg: string }
> = {
  Excellent: { fg: "#7fe093", badgeBg: "#6fd584", badgeFg: "#04140a" },
  Good: { fg: "#c9da6e", badgeBg: "#b3c85c", badgeFg: "#111405" },
  OK: { fg: "#d7c3a6", badgeBg: "#c8ad84", badgeFg: "#1d150a" },
  Weak: { fg: "#f0a35c", badgeBg: "#e08b4c", badgeFg: "#1f0f03" },
  "Very weak": { fg: "#f28b8b", badgeBg: "#e06666", badgeFg: "#1f0606" },
  "Not active": { fg: "#9a9a9a", badgeBg: "#5a5a5a", badgeFg: "#f2f2f2" },
};
const RATING_FALLBACK = { fg: "#9a9a9a", badgeBg: "#5a5a5a", badgeFg: "#f2f2f2" };

export function ratingStyle(rating?: string | null) {
  return (rating && RATING_STYLES[rating]) || RATING_FALLBACK;
}

function ImpactText({ text }: { text: string }) {
  return (
    <div className="text-[12px] leading-relaxed text-[#a99577]">
      <span className="mr-2 text-[11px] font-bold text-[#e58a6a]">IF REMOVED</span>
      {text.split(", ").map((part, i) => (
        <span key={i}>
          {i > 0 && ", "}
          {part.split(/([+-]\d[\d,.]*%?)/g).map((token, j) =>
            /^[+-]\d/.test(token) ? (
              <span
                key={j}
                className="font-bold"
                style={{ color: token.startsWith("-") ? "#ef8f72" : "#86d996" }}
              >
                {token}
              </span>
            ) : (
              <span key={j}>{token}</span>
            )
          )}
        </span>
      ))}
    </div>
  );
}

interface ItemRatingPopoverProps {
  item: ItemAnalyzerItem;
  anchor: { left: number; right: number; top: number; bottomLimit?: number };
}

export default function ItemRatingPopover({ item, anchor }: ItemRatingPopoverProps) {
  const style = ratingStyle(item.rating);
  const parts = item.look_for
    .split(";")
    .map((p) => p.trim())
    .filter(Boolean);
  const popupRef = useRef<HTMLDivElement | null>(null);
  const [popupHeight, setPopupHeight] = useState(0);

  useLayoutEffect(() => {
    const height = popupRef.current?.offsetHeight ?? 0;
    if (height && height !== popupHeight) setPopupHeight(height);
  }, [item, popupHeight]);

  const width = 360;
  const viewportWidth = typeof window !== "undefined" ? window.innerWidth : 1280;
  const viewportHeight = typeof window !== "undefined" ? window.innerHeight : 800;
  const safeBottom = Math.min(anchor.bottomLimit ?? viewportHeight, viewportHeight) - 8;
  const maxHeight = Math.max(140, safeBottom - 8);
  const measuredHeight = popupHeight || 280;
  let left = anchor.right + 12;
  if (left + width > viewportWidth - 8) {
    left = Math.max(8, anchor.left - width - 12);
  }
  let top = anchor.top;
  if (top + measuredHeight > safeBottom) {
    top = safeBottom - measuredHeight;
  }
  top = Math.max(8, Math.min(top, viewportHeight - measuredHeight - 8));

  return (
    <div
      ref={popupRef}
      className="pointer-events-none fixed z-[60] max-w-[calc(100vw-16px)] overflow-y-auto rounded-xl border border-[#29322b] bg-[#0b100d] p-4 shadow-[0_18px_48px_rgba(0,0,0,0.82)]"
      style={{ left, top, width, maxHeight }}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="truncate text-[13px] font-semibold text-white">{item.short_name}</div>
          <div className="truncate text-[11px] text-[#8a7a5a]">{item.slot}</div>
        </div>
        <span
          className="shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-bold"
          style={{ backgroundColor: style.badgeBg, color: style.badgeFg }}
        >
          {item.rating}
        </span>
      </div>

      <div className="mt-3 space-y-3">
        <div className="text-[12px] leading-relaxed">
          <span className="mr-2 text-[11px] font-bold text-[#b39a6b]">WHY</span>
          <span className="text-[#c3b092]">{item.reason}</span>
        </div>

        <div>
          <div className="text-[11px] font-bold text-[#7fd0e8]">LOOK FOR</div>
          <div className="mt-1 space-y-1">
            {parts.map((part, i) => {
              if (part.toLowerCase().startsWith("gear totals")) {
                return (
                  <div key={i} className="pl-4 text-[10px] text-[#8a7a5a]">
                    {part}
                  </div>
                );
              }
              return (
                <div key={i} className="flex gap-2 text-[12px] leading-snug text-[#d5eaf2]">
                  <span className="mt-0.5 shrink-0 text-[11px] font-bold text-[#7fd0e8]">◆</span>
                  <span>{part}</span>
                </div>
              );
            })}
          </div>
        </div>

        <ImpactText text={item.impact} />
      </div>
    </div>
  );
}
