"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, ChevronDown, ChevronUp, ClipboardPaste, GripVertical, Loader2, Plus, Shield, Sparkles, X } from "lucide-react";
import { useI18n, useLocalizedGameTexts } from "@/lib/i18n";
import { errorText } from "@/lib/translate";
import {
  AttachedBuildElement,
  BuildGuide,
  ItemRating,
  MobalyticsItem,
  SquireConfig,
  SquireDps,
  SquireSkill,
  deleteBuildGuide,
  deleteSquireItem,
  getBuildGuide,
  getSquireGear,
  rateEquippedItems,
  setBuildGuideStage,
  setSquireConfig,
  setSquireItem,
  setSquireSkills,
  uploadBuildGuide,
} from "@/lib/api";
import ItemAdvicePopover from "./ItemAdvicePopover";
import ItemHoverCard, { RuneSocketPip, ratingColors, splitMods } from "./ItemHoverCard";
import { DRAG_MIME } from "./MobalyticsPanel";

interface EquipmentPaperdollProps {
  items: MobalyticsItem[];
  /** Weapons of weapon sets 2 and 3 */
  swapItems?: MobalyticsItem[];
  /** The weapon set PoB2 calculates with; missing in builds imported before it was read */
  activeWeaponSet?: number;
  sessionId: string | null;
  variantIdx: number;
  onSelectElement: (el: AttachedBuildElement) => void;
}

/** Slot ids of weapon sets 1, 2 and 3: mainHand, mainHandSwap, mainHandSet3 */
const WEAPON_SETS = [
  { set: 1, suffix: "", label: "I" },
  { set: 2, suffix: "Swap", label: "II" },
  { set: 3, suffix: "Set3", label: "III" },
];

function makeItemElement(item: MobalyticsItem, prefix?: string): AttachedBuildElement {
  const slotLabel = prefix ? `${prefix} • ${item.slot_label}` : item.slot_label;
  return {
    kind: "item",
    name: item.name,
    subtitle: `${slotLabel}${item.is_unique ? " • Unique" : ""}`,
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
const LocNameContext = createContext<(name: string) => string>((n) => n);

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
  dragPrefix?: string;
  onSelect: (clicked: { item: MobalyticsItem; box: DOMRect }) => void;
  onClickEmpty?: () => void;
  onHover: (item: MobalyticsItem | null, box?: DOMRect) => void;
}

function SlotBox({
  item,
  label,
  className = "",
  imgClass = "max-h-[82%] max-w-[82%]",
  dragPrefix,
  onSelect,
  onClickEmpty,
  onHover,
}: SlotBoxProps) {
  const ratings = useContext(RatingsContext);
  const locName = useContext(LocNameContext);
  const { ts } = useI18n();
  const rating = item && !dragPrefix ? ratings[item.slot]?.rating : null;
  const selected = useContext(SelectedContext) === item?.slot;
  const socketInfo = item ? splitMods(item) : null;
  const handleDragStart = (e: React.DragEvent) => {
    if (!item) return;
    e.dataTransfer.setData(DRAG_MIME, JSON.stringify(makeItemElement(item, dragPrefix)));
    e.dataTransfer.effectAllowed = "copy";
    onHover(null); // the card would cover the chat it is dragged to
  };

  return (
    <div
      draggable={Boolean(item)}
      onDragStart={handleDragStart}
      onClick={(e) => {
        if (item) {
          onSelect({ item, box: e.currentTarget.getBoundingClientRect() });
        } else if (onClickEmpty) {
          onClickEmpty();
        }
      }}
      onMouseEnter={(e) => onHover(item || null, e.currentTarget.getBoundingClientRect())}
      onMouseLeave={() => onHover(null)}
      className={`group relative flex flex-col items-center justify-center rounded-sm border transition ${rarityBorder(
        item
      )} ${
        item
          ? "cursor-pointer active:cursor-grabbing"
          : onClickEmpty
            ? "cursor-pointer opacity-75 hover:border-[#dfba78]/70 hover:opacity-100"
            : "opacity-55"
      } ${item && selected ? "ring-2 ring-[#f3d46d]" : ""} ${className}`}
    >
      {rating && (
        <span
          className="pointer-events-none absolute -top-2 left-1/2 z-20 -translate-x-1/2 whitespace-nowrap rounded-full px-1.5 py-px text-[8px] font-bold uppercase tracking-wide"
          style={ratingColors(rating)}
        >
          {ts(rating)}
        </span>
      )}
      {item ? (
        <>
          {socketInfo && socketInfo.totalSockets > 0 && (
            <div className="pointer-events-none absolute left-1.5 top-1.5 z-10 flex flex-col gap-1">
              {Array.from({ length: Math.min(socketInfo.totalSockets, 4) }).map((_, idx) => {
                const filled = idx < socketInfo.filledSockets;
                return (
                  <RuneSocketPip
                    key={idx}
                    rune={filled ? locName(socketInfo.runes[idx] ?? "") : undefined}
                    accentOf={filled ? socketInfo.runes[idx] : undefined}
                    filled={filled}
                    size="sm"
                  />
                );
              })}
            </div>
          )}
          <GripVertical className="pointer-events-none absolute right-1 top-1 h-3 w-3 text-white/30 opacity-0 transition group-hover:opacity-100" />
          {item.icon_url ? (
            <img
              src={item.icon_url}
              alt={locName(item.name)}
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
              {locName(item.name)}
            </div>
          </div>
        </>
      ) : (
        <span className="text-[10px] text-[#5e515c]">{label}</span>
      )}
    </div>
  );
}

const DEFAULT_SQUIRE_CONFIG: SquireConfig = {
  skill_damage_pct: 100,
  skill_speed_pct: 100,
  recent_skills: 1,
};

export default function EquipmentPaperdoll({
  items,
  swapItems,
  activeWeaponSet,
  sessionId,
  variantIdx,
  onSelectElement,
}: EquipmentPaperdollProps) {
  const { t, ts } = useI18n();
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
  // The weapon set the player picked; until then the one PoB2 uses, or the first with weapons
  const [pickedSet, setPickedSet] = useState<number | null>(null);
  const [view, setView] = useState<"character" | "squire">("character");
  const [squireItems, setSquireItems] = useState<MobalyticsItem[]>([]);
  const [squireSkills, setSquireSkillsState] = useState<SquireSkill[]>([]);
  const [newSkillName, setNewSkillName] = useState("");
  const [newSkillKind, setNewSkillKind] = useState<"skill" | "support">("skill");
  const [newSkillLevel, setNewSkillLevel] = useState(20);
  const [newSkillQuality, setNewSkillQuality] = useState(0);
  const [squireConfig, setSquireConfigState] = useState<SquireConfig>(DEFAULT_SQUIRE_CONFIG);
  const [squireDps, setSquireDps] = useState<SquireDps | null>(null);
  const [squireDetailsOpen, setSquireDetailsOpen] = useState(false);
  const [squirePasteSlot, setSquirePasteSlot] = useState<string | null>(null);
  const [squireRawText, setSquireRawText] = useState("");
  const [squireBusy, setSquireBusy] = useState(false);
  const [squireError, setSquireError] = useState<string | null>(null);
  const [selectedSquire, setSelectedSquire] = useState<MobalyticsItem | null>(null);
  const closeAdvice = useCallback(() => setAdvised(null), []);
  const openSquirePaste = useCallback((slot: string) => {
    setSquireError(null);
    setSquireRawText("");
    setSquirePasteSlot(slot);
  }, []);

  useEffect(() => {
    let current = true;
    setAdvised(null);
    setPickedSet(null);
    setGuide(null);
    setSelectedSquire(null);
    setSquirePasteSlot(null);
    setSquireRawText("");
    setNewSkillName("");
    setSquireConfigState(DEFAULT_SQUIRE_CONFIG);
    setSquireError(null);
    if (sessionId) {
      getBuildGuide(sessionId, variantIdx)
        .then((found) => current && setGuide(found))
        .catch(() => {});
      getSquireGear(sessionId)
        .then((state) => {
          if (!current) return;
          setSquireItems(state.items ?? []);
          setSquireSkillsState(state.skills ?? []);
          if (state.config) setSquireConfigState(state.config);
          setSquireDps(state.dps ?? null);
        })
        .catch(() => {
          if (!current) return;
          setSquireItems([]);
          setSquireSkillsState([]);
          setSquireConfigState(DEFAULT_SQUIRE_CONFIG);
          setSquireDps(null);
        });
    } else {
      setSquireItems([]);
      setSquireSkillsState([]);
      setSquireDps(null);
    }
    return () => {
      current = false;
    };
  }, [items, sessionId, variantIdx]);

  const handleEquipSquire = async () => {
    if (!sessionId || !squireRawText.trim() || squireBusy) return;
    setSquireBusy(true);
    setSquireError(null);
    try {
      const res = await setSquireItem(sessionId, squireRawText.trim(), squirePasteSlot || undefined);
      setSquireItems(res.items);
      if (res.config) setSquireConfigState(res.config);
      setSquireDps(res.dps ?? null);
      setSelectedSquire(res.item);
      setSquireRawText("");
      setSquirePasteSlot(null);
    } catch (err) {
      setSquireError(err instanceof Error ? err.message : String(err));
    } finally {
      setSquireBusy(false);
    }
  };

  const handleRemoveSquire = async (slot: string) => {
    if (!sessionId || squireBusy) return;
    setSquireBusy(true);
    setSquireError(null);
    try {
      const state = await deleteSquireItem(sessionId, slot);
      setSquireItems(state.items);
      if (state.config) setSquireConfigState(state.config);
      setSquireDps(state.dps ?? null);
      if (selectedSquire?.slot === slot) setSelectedSquire(null);
    } catch (err) {
      setSquireError(err instanceof Error ? err.message : String(err));
    } finally {
      setSquireBusy(false);
    }
  };

  const handleSaveSquireConfig = async (next: SquireConfig) => {
    setSquireConfigState(next);
    if (!sessionId) return;
    try {
      const state = await setSquireConfig(sessionId, next);
      setSquireSkillsState(state.skills ?? []);
      setSquireConfigState(state.config);
      setSquireDps(state.dps ?? null);
    } catch (err) {
      setSquireError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleSaveSquireSkills = async (next: SquireSkill[]) => {
    if (!sessionId || squireBusy) return;
    setSquireBusy(true);
    setSquireError(null);
    try {
      const state = await setSquireSkills(sessionId, next);
      setSquireSkillsState(state.skills ?? []);
      if (state.config) setSquireConfigState(state.config);
      setSquireDps(state.dps ?? null);
    } catch (err) {
      setSquireError(err instanceof Error ? err.message : String(err));
    } finally {
      setSquireBusy(false);
    }
  };

  const handleAddSquireSkill = () => {
    const trimmed = newSkillName.trim();
    if (!trimmed || squireSkills.length >= 5) return;
    const next: SquireSkill[] = [
      ...squireSkills,
      { name: trimmed, kind: newSkillKind, level: newSkillLevel, quality: newSkillQuality },
    ];
    setNewSkillName("");
    void handleSaveSquireSkills(next);
  };

  const changeGuide = async (change: (sid: string) => Promise<BuildGuide | null>) => {
    if (!sessionId || guideBusy) return;
    setGuideBusy(true);
    setRatingError(null);
    try {
      const changed = await change(sessionId);
      setGuide(changed && variantIdx > 0 ? await getBuildGuide(sessionId, variantIdx) : changed);
    } catch (err) {
      setRatingError(errorText("err.guide", err));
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
        setRatingError(errorText("err.rate", err));
      }
    } finally {
      if (request === requestRef.current) setRating(false);
    }
  };

  const bySlot: Record<string, MobalyticsItem> = {};
  for (const it of [...items, ...(swapItems ?? [])]) {
    bySlot[it.slot] = it;
  }
  const squireBySlot: Record<string, MobalyticsItem> = {};
  for (const it of squireItems) {
    squireBySlot[it.slot] = it;
  }
  const filledSets = WEAPON_SETS.filter(({ suffix }) => bySlot[`mainHand${suffix}`] || bySlot[`offHand${suffix}`]);
  const shownSet =
    WEAPON_SETS.find(({ set }) => set === pickedSet) ??
    filledSets.find(({ set }) => set === activeWeaponSet) ??
    filledSets[0] ??
    WEAPON_SETS[0];
  const weaponSetOf = (slot: string) => WEAPON_SETS.find(({ suffix }) => new RegExp(`^(main|off)Hand${suffix}$`).test(slot))?.set;
  const advisedSet = advised ? weaponSetOf(advised.item.slot) : undefined;

  const allItemNames = useMemo(
    () => [...items, ...(swapItems ?? []), ...squireItems].flatMap((it) => [it.name, ...splitMods(it).runes]).filter(Boolean),
    [items, swapItems, squireItems]
  );
  const { locName } = useLocalizedGameTexts(allItemNames, []);

  return (
    <RatingsContext.Provider value={ratings}>
    <SelectedContext.Provider value={view === "squire" ? selectedSquire?.slot ?? null : advised?.item.slot ?? null}>
    <LocNameContext.Provider value={locName}>
    <div className="flex flex-col items-center py-1.5 [overflow-anchor:none]">
      <div className="mb-2 flex flex-wrap items-center justify-center gap-x-2.5 gap-y-1.5 text-[11px] text-[#9c8985]">
        <div className="inline-flex rounded border border-[#3a2618] bg-[#0e090a] p-0.5 text-[11px]">
          <button
            type="button"
            onClick={() => {
              setView("character");
              setSelectedSquire(null);
            }}
            className={`rounded-sm px-2 py-0.5 font-medium transition ${
              view === "character" ? "bg-[#2a1b10] text-[#f3dca4]" : "text-[#9c8985] hover:text-[#f3e9dc]"
            }`}
          >
            {t("equip.character")}
          </button>
          <button
            type="button"
            onClick={() => {
              setView("squire");
              setAdvised(null);
            }}
            className={`rounded-sm px-2 py-0.5 font-medium transition ${
              view === "squire" ? "bg-[#2a1b10] text-[#f3dca4]" : "text-[#9c8985] hover:text-[#f3e9dc]"
            }`}
          >
            {t("equip.squire")}
            {squireItems.length > 0 ? ` (${squireItems.length}/6)` : ""}
          </button>
        </div>
        {view === "character" ? (
        <>
        <span>{t("equip.hint")}</span>
        <button
          type="button"
          onClick={() => void rateItems()}
          disabled={rating || !sessionId}
          className="inline-flex items-center gap-1 rounded border border-[#5c4527] bg-[#18110a] px-2 py-0.5 text-[11px] font-medium text-[#dfba78] transition hover:border-[#dfba78] disabled:opacity-50"
          title={t("equip.rate_tip")}
        >
          {rating ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3" />}
          {t("equip.rate")}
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
                aria-label={t("equip.guide_stage")}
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
              aria-label={t("equip.remove_guide")}
              title={t("equip.remove_guide")}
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
            className="inline-flex items-center gap-1 rounded border border-[#5c4527] bg-[#18110a] px-2 py-0.5 text-[11px] font-medium text-[#dfba78] transition hover:border-[#dfba78] disabled:opacity-50"
            title={t("equip.add_guide_tip")}
          >
            {guideBusy ? <Loader2 className="h-3 w-3 animate-spin" /> : <BookOpen className="h-3 w-3" />}
            {t("equip.add_guide")}
          </button>
        )}
        </>
        ) : (
        <>
          <span>{t("equip.squire_hint")}</span>
          <button
            type="button"
            onClick={() => openSquirePaste("")}
            disabled={!sessionId}
            className="inline-flex items-center gap-1 rounded border border-[#5c4527] bg-[#18110a] px-2 py-0.5 text-[11px] font-medium text-[#dfba78] transition hover:border-[#dfba78] disabled:opacity-50"
          >
            <ClipboardPaste className="h-3 w-3" />
            {t("equip.squire_paste")}
          </button>
        </>
        )}
      </div>
      {(view === "character" ? ratingError : squirePasteSlot === null ? squireError : null) && (
        <div className="mb-2 max-w-xl rounded border border-[#8f2929]/60 bg-[#240d0f] px-3 py-1 text-xs text-[#f2a7a7]">
          {view === "character" ? ratingError : squireError}
        </div>
      )}

      {view === "squire" ? (
        <div className="w-full overflow-x-auto pb-0.5">
          {squireDps && (
            <div className="mx-auto mb-2.5 w-full max-w-[396px] rounded-lg border border-[#3a2618] bg-[#0e090a]/95 px-3 py-2 text-[11px]">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    <span className="text-[#9c8985]">
                      {t(squireDps.source === "pob2" ? "equip.squire_pob_dps" : "equip.squire_dps")}
                    </span>
                    <span className="font-mono text-sm font-semibold text-[#f3dca4]">
                      {(squireDps.source === "pob2" ? squireDps.pob2_minion_dps : squireDps.estimated_dps).toLocaleString(
                        undefined,
                        { maximumFractionDigits: 1 }
                      )}
                    </span>
                  </div>
                  <div className="mt-0.5 flex flex-wrap gap-x-2.5 gap-y-0.5 font-mono text-[10px] text-[#b9aa9e]">
                    <span>
                      {t("equip.squire_avg_hit")} {squireDps.average_hit.toLocaleString(undefined, { maximumFractionDigits: 1 })}
                    </span>
                    <span>APS {squireDps.aps.toFixed(2)}</span>
                    <span>Crit {squireDps.crit_chance_pct.toFixed(1)}% ({squireDps.crit_multiplier.toFixed(2)}x)</span>
                    {squireDps.pob2_minion_life > 0 && (
                      <span>Life {Math.round(squireDps.pob2_minion_life).toLocaleString()}</span>
                    )}
                    {squireDps.pob2_minion_ehp > 0 && (
                      <span>EHP {Math.round(squireDps.pob2_minion_ehp).toLocaleString()}</span>
                    )}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setSquireDetailsOpen((open) => !open)}
                  aria-expanded={squireDetailsOpen}
                  className="shrink-0 rounded border border-[#3a2618] bg-[#160f0d] p-1 text-[#dfba78] transition hover:border-[#dfba78]"
                >
                  {squireDetailsOpen ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                </button>
              </div>
              {squireDetailsOpen && (
                <div className="mt-2 space-y-1.5 border-t border-[#241316] pt-2">
                  <div className="flex flex-wrap items-center gap-2 text-[10px] text-[#9c8985]">
                    <label className="inline-flex items-center gap-1">
                      <span>{t("equip.squire_skill_dmg")}</span>
                      <input
                        type="number"
                        min={10}
                        max={2000}
                        value={squireConfig.skill_damage_pct}
                        onChange={(e) => setSquireConfigState({ ...squireConfig, skill_damage_pct: Number(e.target.value) || 100 })}
                        onBlur={() => void handleSaveSquireConfig(squireConfig)}
                        className="w-14 rounded border border-[#3a2618] bg-[#070506] px-1 py-0.5 font-mono text-[#f3e9dc] focus:border-[#dfba78] focus:outline-none"
                      />
                    </label>
                    <label className="inline-flex items-center gap-1">
                      <span>{t("equip.squire_skill_spd")}</span>
                      <input
                        type="number"
                        min={10}
                        max={500}
                        value={squireConfig.skill_speed_pct}
                        onChange={(e) => setSquireConfigState({ ...squireConfig, skill_speed_pct: Number(e.target.value) || 100 })}
                        onBlur={() => void handleSaveSquireConfig(squireConfig)}
                        className="w-12 rounded border border-[#3a2618] bg-[#070506] px-1 py-0.5 font-mono text-[#f3e9dc] focus:border-[#dfba78] focus:outline-none"
                      />
                    </label>
                    <label className="inline-flex items-center gap-1">
                      <span>{t("equip.squire_recent_skills")}</span>
                      <input
                        type="number"
                        min={0}
                        max={5}
                        value={squireConfig.recent_skills}
                        onChange={(e) => {
                          const next = { ...squireConfig, recent_skills: Math.max(0, Math.min(5, Number(e.target.value) || 0)) };
                          void handleSaveSquireConfig(next);
                        }}
                        className="w-10 rounded border border-[#3a2618] bg-[#070506] px-1 py-0.5 font-mono text-[#f3e9dc] focus:border-[#dfba78] focus:outline-none"
                      />
                    </label>
                  </div>
                  {squireDps.breakdown.contributors.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {squireDps.breakdown.contributors.map((label, idx) => (
                        <span
                          key={idx}
                          className="rounded border border-[#33241a] bg-[#160f0d] px-1.5 py-0.5 text-[10px] text-[#dfba78]"
                        >
                          {label}
                        </span>
                      ))}
                    </div>
                  )}
                  {squireDps.notes.length > 0 && (
                    <div className="text-[10px] leading-snug text-[#8b7a75]">
                      {squireDps.notes[0]}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
          <div ref={boardRef} className="relative mx-auto w-fit rounded-xl border border-[#2c1517] bg-[#0b080c]/90 px-4 py-3.5 shadow-[0_16px_50px_rgba(0,0,0,0.75)]">
            <div className="grid grid-cols-[112px_124px_112px] grid-rows-[82px_58px_82px] gap-2.5">
              <SlotBox
                item={squireBySlot.mainHand}
                label={ts("Main Hand")}
                dragPrefix="Squire"
                className="col-start-1 row-start-1 row-span-2"
                onSelect={({ item }) => setSelectedSquire((prev) => (prev?.slot === item.slot ? null : item))}
                onClickEmpty={() => openSquirePaste("mainHand")}
                onHover={setHovered}
              />
              <SlotBox
                item={squireBySlot.helmet}
                label={ts("Helmet")}
                dragPrefix="Squire"
                className="col-start-2 row-start-1"
                onSelect={({ item }) => setSelectedSquire((prev) => (prev?.slot === item.slot ? null : item))}
                onClickEmpty={() => openSquirePaste("helmet")}
                onHover={setHovered}
              />
              <SlotBox
                item={squireBySlot.offHand}
                label={ts("Off Hand")}
                dragPrefix="Squire"
                className="col-start-3 row-start-1 row-span-2"
                onSelect={({ item }) => setSelectedSquire((prev) => (prev?.slot === item.slot ? null : item))}
                onClickEmpty={() => openSquirePaste("offHand")}
                onHover={setHovered}
              />
              <SlotBox
                item={squireBySlot.body}
                label={ts("Body Armour")}
                dragPrefix="Squire"
                className="col-start-2 row-start-2 row-span-2"
                onSelect={({ item }) => setSelectedSquire((prev) => (prev?.slot === item.slot ? null : item))}
                onClickEmpty={() => openSquirePaste("body")}
                onHover={setHovered}
              />
              <SlotBox
                item={squireBySlot.gloves}
                label={ts("Gloves")}
                dragPrefix="Squire"
                className="col-start-1 row-start-3"
                onSelect={({ item }) => setSelectedSquire((prev) => (prev?.slot === item.slot ? null : item))}
                onClickEmpty={() => openSquirePaste("gloves")}
                onHover={setHovered}
              />
              <SlotBox
                item={squireBySlot.boots}
                label={ts("Boots")}
                dragPrefix="Squire"
                className="col-start-3 row-start-3"
                onSelect={({ item }) => setSelectedSquire((prev) => (prev?.slot === item.slot ? null : item))}
                onClickEmpty={() => openSquirePaste("boots")}
                onHover={setHovered}
              />
            </div>

            {selectedSquire && (
              <div className="mt-2.5 flex flex-wrap items-center justify-center gap-2 border-t border-[#241316] pt-2 text-[11px]">
                <span className="max-w-[180px] truncate font-medium text-[#f2de9b]">
                  {locName(selectedSquire.name)}
                </span>
                <button
                  type="button"
                  onClick={() => {
                    onSelectElement(makeItemElement(selectedSquire, "Squire"));
                    setSelectedSquire(null);
                  }}
                  className="rounded border border-[#5c4527] bg-[#18110a] px-2 py-0.5 text-[#dfba78] transition hover:border-[#dfba78]"
                >
                  {t("equip.squire_ask")}
                </button>
                <button
                  type="button"
                  onClick={() => openSquirePaste(selectedSquire.slot)}
                  className="rounded border border-[#3a2618] bg-[#120d0e] px-2 py-0.5 text-[#d9cdbf] transition hover:border-[#dfba78]"
                >
                  {t("equip.squire_replace")}
                </button>
                <button
                  type="button"
                  disabled={squireBusy}
                  onClick={() => void handleRemoveSquire(selectedSquire.slot)}
                  className="rounded border border-[#6e2424] bg-[#1c0c0d] px-2 py-0.5 text-[#f2a7a7] transition hover:border-[#c94a4a] disabled:opacity-50"
                >
                  {t("equip.squire_remove")}
                </button>
              </div>
            )}
          </div>

          <div className="mx-auto mt-2.5 w-full max-w-[396px] rounded-lg border border-[#3a2618] bg-[#0e090a]/95 px-3 py-2 text-[11px]">
            <div className="mb-1.5 flex items-center justify-between text-[10px] font-medium uppercase tracking-wide text-[#9c8985]">
              <span>{t("equip.squire_skills")}</span>
              <span className="font-mono text-[#dfba78]">{squireSkills.length}/5</span>
            </div>
            {squireSkills.length > 0 && (
              <div className="mb-1.5 space-y-1">
                {squireSkills.map((gem, idx) => (
                  <div
                    key={`${gem.name}-${idx}`}
                    className="flex items-center justify-between gap-2 rounded border border-[#2c1d18] bg-[#140d0c] px-2 py-1 text-[11px]"
                  >
                    <div className="flex min-w-0 items-center gap-1.5">
                      <span
                        className={`shrink-0 rounded px-1 py-px text-[9px] font-semibold uppercase ${
                          gem.kind === "support"
                            ? "bg-[#1a2433] text-[#8ab4f8]"
                            : "bg-[#2a1f10] text-[#f3dca4]"
                        }`}
                      >
                        {t(gem.kind === "support" ? "equip.squire_kind_support" : "equip.squire_kind_skill")}
                      </span>
                      <span className="truncate text-[#f3e9dc]">{gem.name}</span>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5 font-mono text-[10px] text-[#9c8985]">
                      <span>
                        {gem.level}
                        {gem.quality > 0 ? ` / ${gem.quality}%` : ""}
                      </span>
                      <button
                        type="button"
                        disabled={squireBusy}
                        onClick={() => void handleSaveSquireSkills(squireSkills.filter((_, i) => i !== idx))}
                        className="text-[#9c8985] hover:text-[#f2a7a7] disabled:opacity-50"
                        aria-label={t("equip.squire_remove")}
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
            {squireSkills.length < 5 && (
              <div className="flex items-center gap-1">
                <select
                  value={newSkillKind}
                  onChange={(e) => setNewSkillKind(e.target.value === "support" ? "support" : "skill")}
                  className="rounded border border-[#3a2618] bg-[#070506] px-1 py-1 text-[10px] text-[#f3e9dc] focus:border-[#dfba78] focus:outline-none"
                >
                  <option value="skill">{t("equip.squire_kind_skill")}</option>
                  <option value="support">{t("equip.squire_kind_support")}</option>
                </select>
                <input
                  type="text"
                  value={newSkillName}
                  onChange={(e) => setNewSkillName(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && handleAddSquireSkill()}
                  placeholder={t("equip.squire_skill_placeholder")}
                  className="min-w-0 flex-1 rounded border border-[#3a2618] bg-[#070506] px-1.5 py-1 text-[10px] text-[#f3e9dc] placeholder:text-[#695552] focus:border-[#dfba78] focus:outline-none"
                />
                <input
                  type="number"
                  min={1}
                  max={40}
                  value={newSkillLevel}
                  onChange={(e) => setNewSkillLevel(Math.max(1, Math.min(40, Number(e.target.value) || 20)))}
                  title="Level"
                  className="w-10 rounded border border-[#3a2618] bg-[#070506] px-1 py-1 font-mono text-[10px] text-[#f3e9dc] focus:border-[#dfba78] focus:outline-none"
                />
                <input
                  type="number"
                  min={0}
                  max={30}
                  value={newSkillQuality}
                  onChange={(e) => setNewSkillQuality(Math.max(0, Math.min(30, Number(e.target.value) || 0)))}
                  title="Quality %"
                  className="w-10 rounded border border-[#3a2618] bg-[#070506] px-1 py-1 font-mono text-[10px] text-[#f3e9dc] focus:border-[#dfba78] focus:outline-none"
                />
                <button
                  type="button"
                  disabled={squireBusy || !newSkillName.trim() || !sessionId}
                  onClick={handleAddSquireSkill}
                  className="rounded border border-[#5c4527] bg-[#18110a] p-1 text-[#dfba78] transition hover:border-[#dfba78] disabled:opacity-50"
                  aria-label="Add gem"
                >
                  <Plus className="h-3.5 w-3.5" />
                </button>
              </div>
            )}
          </div>
        </div>
      ) : (
      /* Authentic PoE 2 Character Equipment Paperdoll */
      <div className="w-full overflow-x-auto pb-0.5">
        <div ref={boardRef} className="relative mx-auto w-fit rounded-xl border border-[#2c1517] bg-[#0b080c]/90 px-4 py-3 shadow-[0_16px_50px_rgba(0,0,0,0.75)]">
        {filledSets.some(({ set }) => set > 1) && (
          <div className="mb-2 flex items-center gap-1.5 text-[11px] text-[#9c8985]" role="group" aria-label={t("equip.weapon_set")}>
            <span className="mr-0.5">{t("equip.weapon_set")}</span>
            {WEAPON_SETS.filter((s) => s.set < 3 || filledSets.includes(s)).map(({ set, label }) => (
              <button
                key={set}
                type="button"
                aria-pressed={set === shownSet.set}
                onClick={() => {
                  setPickedSet(set);
                  setAdvised(null);
                }}
                title={`${t("equip.show_set", { n: set })}${set === activeWeaponSet ? ` (${t("equip.active_set")})` : ""}`}
                className={`min-w-7 rounded border px-2 py-0.5 font-semibold transition ${
                  set === shownSet.set
                    ? "border-[#dfba78] bg-[#1e130b] text-[#f3dca4]"
                    : "border-[#33241a] hover:border-[#7a5828] hover:text-[#f3e9dc]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        )}
        {/* Upper Gear Grid */}
        <div className="grid grid-cols-[96px_48px_112px_48px_96px] grid-rows-[80px_54px_76px_44px] gap-1.5">
          {/* Main Hand (col 1, rows 1-2) */}
          <SlotBox
            item={bySlot[`mainHand${shownSet.suffix}`]}
            label={ts("Main Hand")}
            className="col-start-1 row-start-1 row-span-2"
            onSelect={setAdvised}
            onHover={setHovered}
          />

          {/* Helmet (col 3, row 1) */}
          <SlotBox
            item={bySlot.helmet}
            label={ts("Helmet")}
            className="col-start-3 row-start-1"
            onSelect={setAdvised}
            onHover={setHovered}
          />

          {/* Off Hand (col 5, rows 1-2) */}
          <SlotBox
            item={bySlot[`offHand${shownSet.suffix}`]}
            label={ts("Off Hand")}
            className="col-start-5 row-start-1 row-span-2"
            onSelect={setAdvised}
            onHover={setHovered}
          />

          {/* Left Ring (col 2, row 2) */}
          <SlotBox
            item={bySlot.leftRing}
            label={ts("Ring")}
            className="col-start-2 row-start-2"
            onSelect={setAdvised}
            onHover={setHovered}
          />

          {/* Body Armour (col 3, rows 2-3) */}
          <SlotBox
            item={bySlot.body}
            label={ts("Body Armour")}
            className="col-start-3 row-start-2 row-span-2"
            onSelect={setAdvised}
            onHover={setHovered}
          />

          {/* Amulet (col 4, row 1 bottom-aligned) */}
          <div className="col-start-4 row-start-1 flex items-end">
            <SlotBox
              item={bySlot.amulet}
              label={ts("Amulet")}
              className="h-[50px] w-full"
              onSelect={setAdvised}
              onHover={setHovered}
            />
          </div>

          {/* Right Ring (col 4, row 2) */}
          <SlotBox
            item={bySlot.rightRing}
            label={ts("Ring")}
            className="col-start-4 row-start-2"
            onSelect={setAdvised}
            onHover={setHovered}
          />

          {/* Gloves (col 1-2 right-aligned, row 3) */}
          <div className="col-start-1 col-span-2 row-start-3 flex justify-end">
            <SlotBox
              item={bySlot.gloves}
              label={ts("Gloves")}
              className="h-full w-[104px]"
              onSelect={setAdvised}
              onHover={setHovered}
            />
          </div>

          {/* Boots (col 4-5 left-aligned, row 3) */}
          <div className="col-start-4 col-span-2 row-start-3 flex justify-start">
            <SlotBox
              item={bySlot.boots}
              label={ts("Boots")}
              className="h-full w-[104px]"
              onSelect={setAdvised}
              onHover={setHovered}
            />
          </div>

          {/* Belt (col 3, row 4) */}
          <SlotBox
            item={bySlot.belt}
            label={ts("Belt")}
            className="col-start-3 row-start-4"
            onSelect={setAdvised}
            onHover={setHovered}
          />
        </div>

        {/* Bottom Flasks & Charms Row */}
        <div className="mt-2.5 flex items-end justify-center gap-2 border-t border-[#241316] pt-2.5">
          <SlotBox
            item={bySlot.flask1}
            label={ts("Flask 1")}
            className="h-[72px] w-[48px]"
            onSelect={setAdvised}
            onHover={setHovered}
          />
          <SlotBox
            item={bySlot.charm1}
            label={ts("Charm 1")}
            className="h-[46px] w-[48px]"
            onSelect={setAdvised}
            onHover={setHovered}
          />
          <SlotBox
            item={bySlot.charm2}
            label={ts("Charm 2")}
            className="h-[46px] w-[48px]"
            onSelect={setAdvised}
            onHover={setHovered}
          />
          <SlotBox
            item={bySlot.charm3}
            label={ts("Charm 3")}
            className="h-[46px] w-[48px]"
            onSelect={setAdvised}
            onHover={setHovered}
          />
          <SlotBox
            item={bySlot.flask2}
            label={ts("Flask 2")}
            className="h-[72px] w-[48px]"
            onSelect={setAdvised}
            onHover={setHovered}
          />
        </div>
        </div>
      </div>
      )}

      {squirePasteSlot !== null && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm">
          <div className="w-full max-w-lg rounded-lg border border-[#4f2428] bg-[#0d0809] shadow-[0_24px_64px_rgba(0,0,0,0.88)]">
            <div className="flex items-center justify-between border-b border-[#2a1618] px-4 py-3">
              <div className="flex items-center gap-2">
                <ClipboardPaste className="h-4 w-4 text-[#dfba78]" />
                <h3 className="font-display text-sm font-semibold text-[#f3e9dc]">
                  {t("equip.squire_paste")}
                  {squirePasteSlot ? ` — ${ts(squirePasteSlot === "mainHand" ? "Main Hand" : squirePasteSlot === "offHand" ? "Off Hand" : squirePasteSlot === "body" ? "Body Armour" : squirePasteSlot.charAt(0).toUpperCase() + squirePasteSlot.slice(1))}` : ""}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setSquirePasteSlot(null)}
                className="rounded p-1 text-[#9c8985] transition hover:bg-[#1d1012] hover:text-[#f3e9dc]"
                aria-label={t("settings.close")}
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="space-y-3 p-4">
              <textarea
                value={squireRawText}
                onChange={(e) => {
                  setSquireRawText(e.target.value);
                  setSquireError(null);
                }}
                rows={7}
                placeholder={t("equip.squire_paste_placeholder")}
                className="w-full rounded border border-[#3a1e20] bg-[#070506] p-2.5 font-mono text-xs text-[#e6ddd4] placeholder:text-[#695552] focus:border-[#9a2c2c] focus:outline-none"
              />
              {squireError && (
                <div className="rounded border border-[#8f2929]/60 bg-[#240d0f] px-3 py-1.5 text-xs text-[#f2a7a7]">
                  {squireError}
                </div>
              )}
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setSquirePasteSlot(null)}
                  className="rounded border border-[#3a2618] px-3 py-1 text-xs text-[#d9cdbf] hover:border-[#7a5828]"
                >
                  {t("settings.close")}
                </button>
                <button
                  type="button"
                  disabled={squireBusy || !squireRawText.trim()}
                  onClick={() => void handleEquipSquire()}
                  className="inline-flex items-center gap-1.5 rounded border border-[#8c6630] bg-[#2a1b10] px-3 py-1 text-xs font-medium text-[#f3dca4] transition hover:border-[#dfba78] disabled:opacity-50"
                >
                  {squireBusy && <Loader2 className="h-3 w-3 animate-spin" />}
                  {t("equip.squire_equip")}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {!advised && hovered && hoveredBox && (
        <ItemHoverCard
          item={hovered}
          rating={view === "character" ? ratings[hovered.slot] : undefined}
          box={hoveredBox}
          board={boardRef.current?.getBoundingClientRect()}
        />
      )}
      {view === "character" && advised && (
        <ItemAdvicePopover
          key={advised.item.slot}
          item={advised.item}
          box={advised.box}
          board={boardRef.current?.getBoundingClientRect()}
          sessionId={sessionId}
          guide={guide?.slots[advised.item.slot]}
          swapGuide={guide?.slots[`${advised.item.slot}Swap`]}
          inactiveSet={Boolean(activeWeaponSet && advisedSet && advisedSet !== activeWeaponSet)}
          onAsk={() => {
            onSelectElement(makeItemElement(advised.item));
            setAdvised(null);
          }}
          onClose={closeAdvice}
        />
      )}
    </div>
    </LocNameContext.Provider>
    </SelectedContext.Provider>
    </RatingsContext.Provider>
  );
}
