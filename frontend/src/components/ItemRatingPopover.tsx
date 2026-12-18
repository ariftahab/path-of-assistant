"use client";

import { useLayoutEffect, useRef, useState } from "react";
import { ItemAnalyzerItem, ItemAnalyzerLookForBlock, ItemAnalyzerLookForItem } from "@/lib/api";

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

const STATUS_STYLE: Record<string, { symbol: string; color: string }> = {
  met: { symbol: "✓", color: "#7fe093" },
  partial: { symbol: "◐", color: "#f0a35c" },
  missing: { symbol: "✕", color: "#e06666" },
  info: { symbol: "◆", color: "#7fd0e8" },
};

const BLOCK_STYLE: Record<string, { label: string; color: string }> = {
  target: { label: "TARGET BUILD", color: "#c9a96a" },
  build: { label: "YOUR BUILD NEEDS", color: "#7fd0e8" },
  general: { label: "GENERAL GUIDANCE", color: "#b58ac9" },
};

function legacyBlocks(text: string): ItemAnalyzerLookForBlock[] {
  const parts = (text || "")
    .split(";")
    .map((p) => p.trim())
    .filter(Boolean);
  if (!parts.length) return [];
  return [{
    source: "general",
    title: "LOOK FOR",
    items: parts.map((part) => ({
      text: part,
      status: part.toLowerCase().startsWith("gear totals") ? "info" : "info",
    })),
  }];
}

function LookForEntry({ entry }: { entry: ItemAnalyzerLookForItem }) {
  const optional = Boolean(entry.optional);
  const status = optional && entry.status === "missing" ? "info" : (entry.status || "info");
  const style = STATUS_STYLE[status] || STATUS_STYLE.info;
  const color = optional ? "#8a7a5a" : style.color;
  return (
    <div className="flex gap-2 text-[12px] leading-snug">
      <span className="mt-0.5 shrink-0 text-[11px] font-bold" style={{ color }}>
        {style.symbol}
      </span>
      <span className={optional ? "text-[#8a8a80]" : "text-[#d5eaf2]"}>
        {entry.text}
        {optional && <span className="ml-1 text-[10px] text-[#8a7a5a]">(optional)</span>}
        {entry.source_title && entry.source_id !== "pob2" && (
          <span className="ml-1.5 text-[10px] text-[#8a7a5a]">
            —{" "}
            {entry.url ? (
              <a
                href={entry.url}
                target="_blank"
                rel="noopener noreferrer"
                className="underline decoration-[#5c5036] underline-offset-2 hover:text-[#dfba78]"
              >
                {entry.source_title}
              </a>
            ) : (
              entry.source_title
            )}
          </span>
        )}
      </span>
    </div>
  );
}

export function LookForBlocks({
  blocks,
  fallbackText,
  compact = false,
}: {
  blocks?: ItemAnalyzerLookForBlock[] | null;
  fallbackText?: string;
  compact?: boolean;
}) {
  const useBlocks = blocks && blocks.length > 0 ? blocks : legacyBlocks(fallbackText || "");
  if (!useBlocks.length) return null;
  return (
    <div>
      <div className="text-[11px] font-bold text-[#7fd0e8]">LOOK FOR</div>
      <div className={`mt-1 ${compact ? "space-y-2" : "space-y-2.5"}`}>
        {useBlocks.map((block, bi) => {
          const style = BLOCK_STYLE[block.source] || { label: block.title, color: "#7fd0e8" };
          const visibleLabel =
            block.source === "target" && block.title
              ? block.title.replace(/^Target:\s*/i, "")
              : style.label;
          return (
            <div key={`${block.source}-${bi}`}>
              <div
                className="text-[10px] font-bold uppercase tracking-wide"
                style={{ color: style.color }}
              >
                {block.source === "target" ? `TARGET · ${visibleLabel}` : visibleLabel}
              </div>
              <div className="mt-0.5 space-y-1">
                {block.items.map((entry, i) => (
                  <LookForEntry key={`${entry.text}-${i}`} entry={entry} />
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function ImpactText({ text }: { text: string }) {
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
  const popupRef = useRef<HTMLDivElement | null>(null);
  const [popupHeight, setPopupHeight] = useState(0);

  useLayoutEffect(() => {
    const height = popupRef.current?.offsetHeight ?? 0;
    if (height && height !== popupHeight) setPopupHeight(height);
  }, [item, popupHeight]);

  const width = 380;
  const viewportWidth = typeof window !== "undefined" ? window.innerWidth : 1280;
  const viewportHeight = typeof window !== "undefined" ? window.innerHeight : 800;
  const safeBottom = Math.min(anchor.bottomLimit ?? viewportHeight, viewportHeight) - 8;
  const maxHeight = Math.max(140, safeBottom - 8);
  const measuredHeight = popupHeight || 300;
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
        <LookForBlocks blocks={item.look_for_blocks} fallbackText={item.look_for} />

        <div className="text-[12px] leading-relaxed">
          <span className="mr-2 text-[11px] font-bold text-[#b39a6b]">WHY</span>
          <span className="text-[#c3b092]">{item.reason}</span>
        </div>

        <ImpactText text={item.impact} />
      </div>
    </div>
  );
}
