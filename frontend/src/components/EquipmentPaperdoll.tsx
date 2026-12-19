"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { BookOpen, GripVertical, Loader2, Shield, Sparkles, X } from "lucide-react";
import {
  AttachedBuildElement,
  BuildGuide,
  ItemRating,
  MobalyticsItem,
  deleteBuildGuide,
  getBuildGuide,
  rateEquippedItems,
  setBuildGuideStage,
  uploadBuildGuide,
} from "@/lib/api";
import ItemAdvicePopover from "./ItemAdvicePopover";
import ItemHoverCard, { ratingColors } from "./ItemHoverCard";
import { DRAG_MIME } from "./MobalyticsPanel";

interface EquipmentPaperdollProps {
  items: MobalyticsItem[];
  sessionId: string | null;
  variantIdx: number;
  onSelectElement: (el: AttachedBuildElement) => void;
}

function makeItemElement(item: MobalyticsItem): AttachedBuildElement {
  return {
    kind: "item",
    name: item.name,
    subtitle: `${item.slot_label}${item.is_unique ? " • Unique" : ""}`,
    icon_url: item.icon_url,
    data: item as unknown as Record<string, unknown>,
  };
}

function rarityBorder(item?: MobalyticsItem): string {
  if (!item) return "border-[#2a232d]/80 bg-[#0d0a0f]/70";
  if (item.is_unique) {
    return "border-[#c96a2b] bg-gradient-to-b from-[#23140b] to-[#110a07] shadow-[inset_0_0_24px_rgba(201,106,43,0.18)] hover:border-[#f08b43]";
  }
  if (item.slot.startsWith("flask") || item.slot.startsWith("charm")) {
    return "border-[#5d68b8] bg-gradient-to-b from-[#131424] to-[#0a0a12] shadow-[inset_0_0_20px_rgba(93,104,184,0.16)] hover:border-[#8592f0]";
  }
  return "border-[#d4b24c]/85 bg-gradient-to-b from-[#1d180e] to-[#0e0c09] shadow-[inset_0_0_24px_rgba(212,178,76,0.14)] hover:border-[#f3d46d]";
}

const NO_RATINGS: Record<string, ItemRating> = {};
const RatingsContext = createContext(NO_RATINGS);
/** Slot whose advice is open */
const SelectedContext = createContext<string | null>(null);

/** The part of a stage name that tells the stages apart: "lvl 28-40 - My guide" -> "lvl 28-40" */
function stageLabels(stages: string[]): string[] {
  const short = stages.map((name) => name.split(" - ")[0].trim());
  return new Set(short).size === stages.length && short.every(Boolean) ? short : stages;
}

interface SlotBoxProps {
  item?: MobalyticsItem;
  label: string;
  className?: string;
  imgClass?: string;
  onSelect: (clicked: { item: MobalyticsItem; box: DOMRect }) => void;
  onHover: (item: MobalyticsItem | null, box?: DOMRect) => void;
}

function SlotBox({
  item,
  label,
  className = "",
  imgClass = "max-h-[82%] max-w-[82%]",
  onSelect,
  onHover,
}: SlotBoxProps) {
  const ratings = useContext(RatingsContext);
  const rating = item ? ratings[item.slot]?.rating : null;
  const selected = useContext(SelectedContext) === item?.slot;
  const handleDragStart = (e: React.DragEvent) => {
    if (!item) return;
    e.dataTransfer.setData(DRAG_MIME, JSON.stringify(makeItemElement(item)));
    e.dataTransfer.effectAllowed = "copy";
    onHover(null); // the card would cover the chat it is dragged to
  };

  return (
    <div
      draggable={Boolean(item)}
      onDragStart={handleDragStart}
      onClick={(e) => item && onSelect({ item, box: e.currentTarget.getBoundingClientRect() })}
      onMouseEnter={(e) => onHover(item || null, e.currentTarget.getBoundingClientRect())}
      onMouseLeave={() => onHover(null)}
      className={`group relative flex flex-col items-center justify-center rounded-sm border transition ${rarityBorder(
        item
      )} ${item ? "cursor-pointer active:cursor-grabbing" : "opacity-55"} ${
        item && selected ? "ring-2 ring-[#f3d46d]" : ""
      } ${className}`}
    >
      {rating && (
        <span
          className="pointer-events-none absolute -top-2 left-1/2 z-20 -translate-x-1/2 whitespace-nowrap rounded-full px-1.5 py-px text-[8px] font-bold uppercase tracking-wide"
          style={ratingColors(rating)}
        >
          {rating}
        </span>
      )}
      {item ? (
        <>
          <GripVertical className="pointer-events-none absolute right-1 top-1 h-3 w-3 text-white/30 opacity-0 transition group-hover:opacity-100" />
          {item.icon_url ? (
            <img
              src={item.icon_url}
              alt={item.name}
              className={`object-contain drop-shadow-[0_4px_12px_rgba(0,0,0,0.85)] ${imgClass}`}
              loading="lazy"
            />
          ) : (
            <Shield className="h-7 w-7 text-[#786062]" />
          )}
          <div className="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/90 via-black/60 to-transparent px-1.5 pb-1 pt-3 text-center">
            <div
              className={`truncate text-[10px] font-semibold leading-tight ${
                item.is_unique ? "text-[#f29f4b]" : "text-[#f2de9b]"
              }`}
            >
              {item.name}
            </div>
          </div>
        </>
      ) : (
        <span className="text-[10px] text-[#5e515c]">{label}</span>
      )}
    </div>
  );
}

export default function EquipmentPaperdoll({
  items,
  sessionId,
  variantIdx,
  onSelectElement,
}: EquipmentPaperdollProps) {
  const [hovered, setHoveredItem] = useState<MobalyticsItem | null>(null);
  const [hoveredBox, setHoveredBox] = useState<DOMRect | null>(null);
  const [ratings, setRatings] = useState(NO_RATINGS);
  const [rating, setRating] = useState(false);
  const [ratingError, setRatingError] = useState<string | null>(null);
  const requestRef = useRef(0);
  const [advised, setAdvised] = useState<{ item: MobalyticsItem; box: DOMRect } | null>(null);
  const boardRef = useRef<HTMLDivElement | null>(null);
  const [guide, setGuide] = useState<BuildGuide | null>(null);
  const [guideBusy, setGuideBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const closeAdvice = useCallback(() => setAdvised(null), []);

  useEffect(() => {
    let current = true;
    setAdvised(null);
    setGuide(null);
    if (sessionId) {
      getBuildGuide(sessionId, variantIdx)
        .then((found) => current && setGuide(found))
        .catch(() => {});
    }
    return () => {
      current = false;
    };
  }, [items, sessionId, variantIdx]);

  const changeGuide = async (change: (sid: string) => Promise<BuildGuide | null>) => {
    if (!sessionId || guideBusy) return;
    setGuideBusy(true);
    setRatingError(null);
    try {
      const changed = await change(sessionId);
      setGuide(changed && variantIdx > 0 ? await getBuildGuide(sessionId, variantIdx) : changed);
    } catch (err) {
      setRatingError(err instanceof Error ? err.message : "Could not read the guide.");
    } finally {
      setGuideBusy(false);
    }
  };

  const setHovered = (item: MobalyticsItem | null, box?: DOMRect) => {
    setHoveredItem(item);
    setHoveredBox(box ?? null);
  };

  // Ratings belong to one build: forget them (and any answer still on its way) when it changes
  useEffect(() => {
    requestRef.current += 1;
    setRatings(NO_RATINGS);
    setRating(false);
    setRatingError(null);
  }, [items, sessionId]);

  const rateItems = async () => {
    if (!sessionId) return;
    const request = ++requestRef.current;
    setRating(true);
    setRatingError(null);
    try {
      const rated = await rateEquippedItems(sessionId);
      if (request === requestRef.current) setRatings(Object.fromEntries(rated.map((r) => [r.slot, r])));
    } catch (err) {
      if (request === requestRef.current) {
        setRatingError(err instanceof Error ? err.message : "Could not rate the items.");
      }
    } finally {
      if (request === requestRef.current) setRating(false);
    }
  };

  const bySlot: Record<string, MobalyticsItem> = {};
  for (const it of items) {
    bySlot[it.slot] = it;
  }

  return (
    <RatingsContext.Provider value={ratings}>
    <SelectedContext.Provider value={advised?.item.slot ?? null}>
    <div className="flex flex-col items-center py-4 [overflow-anchor:none]">
      <div className="mb-3 flex flex-wrap items-center justify-center gap-2.5 text-xs text-[#9c8985]">
        <span>
          <span className="text-[#dfba78]">Click</span> an item for an upgrade suggestion, or{" "}
          <span className="text-[#dfba78]">drag</span> it to the chat.
        </span>
        <button
          type="button"
          onClick={() => void rateItems()}
          disabled={rating || !sessionId}
          className="inline-flex items-center gap-1.5 rounded border border-[#5c4527] bg-[#18110a] px-2.5 py-1 text-[11px] font-medium text-[#dfba78] transition hover:border-[#dfba78] disabled:opacity-50"
          title="Rate every equipped item with your installed Path of Building 2"
        >
          {rating ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
          Rate my items
        </button>
        <input
          ref={fileRef}
          type="file"
          accept=".build,.zip,.json"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file) void changeGuide((sid) => uploadBuildGuide(sid, file));
          }}
        />
        {guide ? (
          <span className="inline-flex max-w-full items-center gap-1.5 rounded border border-[#33241a] px-2 py-1 text-[11px]">
            <BookOpen className="h-3.5 w-3.5 shrink-0 text-[#dfba78]" />
            {guide.stages.length > 1 ? (
              <select
                value={guide.stage}
                disabled={guideBusy}
                onChange={(e) => {
                  const stage = Number(e.target.value);
                  void changeGuide((sid) => setBuildGuideStage(sid, stage));
                }}
                aria-label="Guide stage"
                title={guide.stages[guide.stage] ?? guide.name}
                className="max-w-[180px] bg-[#0b080c] text-[#d9cdbf] focus:outline-none"
              >
                {stageLabels(guide.stages).map((name, i) => (
                  <option key={i} value={i}>
                    {name}
                  </option>
                ))}
              </select>
            ) : (
              <span className="max-w-[180px] truncate" title={guide.description || guide.name}>
                {guide.name}
              </span>
            )}
            <button
              type="button"
              disabled={guideBusy}
              onClick={() => void changeGuide(deleteBuildGuide)}
              aria-label="Remove guide"
              title="Remove guide"
              className="hover:text-[#f3e9dc]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </span>
        ) : (
          <button
            type="button"
            onClick={() => fileRef.current?.click()}
            disabled={guideBusy || !sessionId}
            className="inline-flex items-center gap-1.5 rounded border border-[#5c4527] bg-[#18110a] px-2.5 py-1 text-[11px] font-medium text-[#dfba78] transition hover:border-[#dfba78] disabled:opacity-50"
            title="A guide's .build file, or the .zip Mobalytics exports. Suggestions then also show what the guide wants."
          >
            {guideBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <BookOpen className="h-3.5 w-3.5" />}
            Add guide
          </button>
        )}
      </div>
      {ratingError && (
        <div className="mb-3 max-w-xl rounded border border-[#8f2929]/60 bg-[#240d0f] px-3 py-1.5 text-xs text-[#f2a7a7]">
          {ratingError}
        </div>
      )}

      {/* Authentic PoE 2 Character Equipment Paperdoll */}
      <div className="w-full overflow-x-auto pb-1">
        <div ref={boardRef} className="relative mx-auto w-fit rounded-xl border border-[#2c1517] bg-[#0b080c]/90 p-5 shadow-[0_16px_50px_rgba(0,0,0,0.75)]">
        {/* Upper Gear Grid */}
        <div className="grid grid-cols-[104px_52px_118px_52px_104px] grid-rows-[92px_60px_88px_50px] gap-2">
          {/* Main Hand (col 1, rows 1-2) */}
          <SlotBox
            item={bySlot.mainHand}
            label="Main Hand"
            className="col-start-1 row-start-1 row-span-2"
            onSelect={setAdvised}
            onHover={setHovered}
          />

          {/* Helmet (col 3, row 1) */}
          <SlotBox
            item={bySlot.helmet}
            label="Helmet"
            className="col-start-3 row-start-1"
            onSelect={setAdvised}
            onHover={setHovered}
          />

          {/* Off Hand (col 5, rows 1-2) */}
          <SlotBox
            item={bySlot.offHand}
            label="Off Hand"
            className="col-start-5 row-start-1 row-span-2"
            onSelect={setAdvised}
            onHover={setHovered}
          />

          {/* Left Ring (col 2, row 2) */}
          <SlotBox
            item={bySlot.leftRing}
            label="Ring"
            className="col-start-2 row-start-2"
            onSelect={setAdvised}
            onHover={setHovered}
          />

          {/* Body Armour (col 3, rows 2-3) */}
          <SlotBox
            item={bySlot.body}
            label="Body Armour"
            className="col-start-3 row-start-2 row-span-2"
            onSelect={setAdvised}
            onHover={setHovered}
          />

          {/* Amulet (col 4, row 1 bottom-aligned) */}
          <div className="col-start-4 row-start-1 flex items-end">
            <SlotBox
              item={bySlot.amulet}
              label="Amulet"
              className="h-[58px] w-full"
              onSelect={setAdvised}
              onHover={setHovered}
            />
          </div>

          {/* Right Ring (col 4, row 2) */}
          <SlotBox
            item={bySlot.rightRing}
            label="Ring"
            className="col-start-4 row-start-2"
            onSelect={setAdvised}
            onHover={setHovered}
          />

          {/* Gloves (col 1-2 right-aligned, row 3) */}
          <div className="col-start-1 col-span-2 row-start-3 flex justify-end">
            <SlotBox
              item={bySlot.gloves}
              label="Gloves"
              className="h-full w-[112px]"
              onSelect={setAdvised}
              onHover={setHovered}
            />
          </div>

          {/* Boots (col 4-5 left-aligned, row 3) */}
          <div className="col-start-4 col-span-2 row-start-3 flex justify-start">
            <SlotBox
              item={bySlot.boots}
              label="Boots"
              className="h-full w-[112px]"
              onSelect={setAdvised}
              onHover={setHovered}
            />
          </div>

          {/* Belt (col 3, row 4) */}
          <SlotBox
            item={bySlot.belt}
            label="Belt"
            className="col-start-3 row-start-4"
            onSelect={setAdvised}
            onHover={setHovered}
          />
        </div>

        {/* Bottom Flasks & Charms Row */}
        <div className="mt-4 flex items-end justify-center gap-2.5 border-t border-[#241316] pt-4">
          <SlotBox
            item={bySlot.flask1}
            label="Flask 1"
            className="h-[88px] w-[54px]"
            onSelect={setAdvised}
            onHover={setHovered}
          />
          <SlotBox
            item={bySlot.charm1}
            label="Charm 1"
            className="h-[54px] w-[54px]"
            onSelect={setAdvised}
            onHover={setHovered}
          />
          <SlotBox
            item={bySlot.charm2}
            label="Charm 2"
            className="h-[54px] w-[54px]"
            onSelect={setAdvised}
            onHover={setHovered}
          />
          <SlotBox
            item={bySlot.charm3}
            label="Charm 3"
            className="h-[54px] w-[54px]"
            onSelect={setAdvised}
            onHover={setHovered}
          />
          <SlotBox
            item={bySlot.flask2}
            label="Flask 2"
            className="h-[88px] w-[54px]"
            onSelect={setAdvised}
            onHover={setHovered}
          />
        </div>
        </div>
      </div>

      {!advised && hovered && hoveredBox && (
        <ItemHoverCard
          item={hovered}
          rating={ratings[hovered.slot]}
          box={hoveredBox}
          board={boardRef.current?.getBoundingClientRect()}
        />
      )}
      {advised && (
        <ItemAdvicePopover
          key={advised.item.slot}
          item={advised.item}
          box={advised.box}
          board={boardRef.current?.getBoundingClientRect()}
          sessionId={sessionId}
          guide={guide?.slots[advised.item.slot]}
          swapGuide={guide?.slots[`${advised.item.slot}Swap`]}
          onAsk={() => {
            onSelectElement(makeItemElement(advised.item));
            setAdvised(null);
          }}
          onClose={closeAdvice}
        />
      )}
    </div>
    </SelectedContext.Provider>
    </RatingsContext.Provider>
  );
}
