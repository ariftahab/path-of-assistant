"use client";

import { useEffect, useState } from "react";
import { BookOpen, GripVertical } from "lucide-react";
import { AttachedBuildElement, GuideSkill, MobalyticsSkill, getBuildGuide } from "@/lib/api";
import { HAVE } from "./ItemAdvicePopover";
import { DRAG_MIME } from "./MobalyticsPanel";

interface SkillsGridProps {
  sessionId: string | null;
  variantIdx: number;
  skills: MobalyticsSkill[];
  gemRequirements?: { str?: number; dex?: number; int?: number };
  onSelectElement: (el: AttachedBuildElement) => void;
}

/** "Lv 7 · 12%" for a gem imported with its level; empty for level 1 without quality or no data. */
function gemLevelLabel(gem: { level?: number | null; quality?: number | null }): string {
  const parts: string[] = [];
  if (typeof gem.level === "number" && gem.level > 1) parts.push(`Lv ${gem.level}`);
  if (typeof gem.quality === "number" && gem.quality > 0) parts.push(`${gem.quality}%`);
  return parts.join(" · ");
}

/** The guide's skills, closed until the player opens it. */
function GuideSkills({ skills }: { skills: GuideSkill[] }) {
  const now = skills.filter((s) => s.from_level === null);
  const used = now.filter((s) => s.have === "yes").length;
  return (
    <details className="rounded-lg border border-[#2c1517] bg-[#0e0809]/90 text-xs">
      <summary className="flex cursor-pointer items-center gap-2 px-4 py-2.5 text-[#dfba78]">
        <BookOpen className="h-3.5 w-3.5" />
        Your guide&apos;s skills
        <span className="text-[#9c8985]">
          you use {used} of {now.length}
        </span>
      </summary>
      <div className="grid gap-x-6 gap-y-3 border-t border-[#261315] px-4 py-3 sm:grid-cols-2 lg:grid-cols-3">
        {skills.map((skill, i) => (
          <div key={i}>
            <div className="flex items-center gap-2 font-semibold text-[#f3e8dc]" title={HAVE[skill.have].label}>
              {HAVE[skill.have].icon}
              {skill.name}
              {skill.from_level !== null && (
                <span className="font-normal text-[#f0a35c]">from level {skill.from_level}</span>
              )}
            </div>
            {skill.supports.map((support, j) => (
              <div
                key={j}
                className="ml-5 mt-0.5 flex items-center gap-2 text-[#cfc3bc]"
                title={support.have === "partly" ? "You use another tier of this gem" : HAVE[support.have].label}
              >
                {HAVE[support.have].icon}
                {support.name}
              </div>
            ))}
          </div>
        ))}
      </div>
    </details>
  );
}

export default function SkillsGrid({
  sessionId,
  variantIdx,
  skills,
  gemRequirements,
  onSelectElement,
}: SkillsGridProps) {
  const [guideSkills, setGuideSkills] = useState<GuideSkill[]>([]);

  useEffect(() => {
    let current = true;
    setGuideSkills([]);
    if (sessionId) {
      getBuildGuide(sessionId, variantIdx)
        .then((guide) => current && setGuideSkills(guide?.skills ?? []))
        .catch(() => {});
    }
    return () => {
      current = false;
    };
  }, [skills, sessionId, variantIdx]);

  const makeSkillElement = (skill: MobalyticsSkill): AttachedBuildElement => ({
    kind: "skill",
    name: skill.name,
    subtitle: `${skill.supports.length} ${skill.supports.length === 1 ? "Support Gem" : "Support Gems"}`,
    icon_url: skill.icon_url,
    data: skill as unknown as Record<string, unknown>,
  });

  const handleDragStart = (e: React.DragEvent, el: AttachedBuildElement) => {
    e.dataTransfer.setData(DRAG_MIME, JSON.stringify(el));
    e.dataTransfer.effectAllowed = "copy";
  };

  return (
    <div className="space-y-4 py-3">
      {/* Support Gem Capacity Header (like Mobalytics) */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#2c1517] bg-[#0e0809]/90 px-4 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-4">
          {gemRequirements && (
            <div className="flex items-center gap-2">
              <span className="text-[#9c8985]">Support gem requirements:</span>
              <span className="font-semibold text-[#e05b5b]">
                Str {gemRequirements.str ?? 0}
              </span>
              <span className="text-[#5a2c30]">•</span>
              <span className="font-semibold text-[#69c97a]">
                Dex {gemRequirements.dex ?? 0}
              </span>
              <span className="text-[#5a2c30]">•</span>
              <span className="font-semibold text-[#7b9cf5]">
                Int {gemRequirements.int ?? 0}
              </span>
            </div>
          )}
        </div>
        <span className="text-[11px] text-[#8c7470]">
          Drag or click a skill card to ask in chat
        </span>
      </div>

      {guideSkills.length > 0 && <GuideSkills skills={guideSkills} />}

      {/* 3-Column Skill & Support Gem Cards */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {skills.map((skill, idx) => {
          const el = makeSkillElement(skill);
          return (
            <div
              key={`${skill.name}-${idx}`}
              draggable
              onDragStart={(e) => handleDragStart(e, el)}
              onClick={() => onSelectElement(el)}
              className="group cursor-grab rounded-lg border border-[#33181a] bg-[#110a0c]/95 transition hover:border-[#8f2929] active:cursor-grabbing"
            >
              {/* Active Skill Header */}
              <div className="flex items-center gap-3 border-b border-[#261315] px-3.5 py-3">
                <div className="relative h-10 w-10 shrink-0">
                  {skill.icon_url && (
                    <img
                      src={skill.icon_url}
                      alt={skill.name}
                      className="h-10 w-10 rounded border border-[#4a2023] bg-[#070506] object-contain"
                    />
                  )}
                  <span className="absolute -bottom-1 -right-1 flex h-4 w-4 items-center justify-center rounded bg-[#1d0f12] text-[10px] font-bold text-[#e2b66d] ring-1 ring-[#4a2023]">
                    {idx + 1}
                  </span>
                </div>
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-semibold text-[#f3e8dc]">
                    {skill.name}
                    {gemLevelLabel(skill) && (
                      <span className="ml-1.5 text-[11px] font-normal text-[#e2b66d]">{gemLevelLabel(skill)}</span>
                    )}
                  </div>
                  <div className="text-[11px] text-[#9c8985]">
                    {skill.supports.length} {skill.supports.length === 1 ? "support gem" : "support gems"}
                  </div>
                </div>
                <GripVertical className="h-4 w-4 text-[#6e5557] opacity-40 group-hover:opacity-100" />
              </div>

              {/* Linked Support Gems */}
              <div className="space-y-2 p-3">
                {skill.supports.length === 0 ? (
                  <div className="py-1 text-xs text-[#6e5a57]">No linked support gems</div>
                ) : (
                  skill.supports.map((sub) => (
                    <div
                      key={sub.name}
                      className="flex items-center gap-2.5 text-xs text-[#dfd8cf]"
                    >
                      {sub.icon_url ? (
                        <img
                          src={sub.icon_url}
                          alt={sub.name}
                          className="h-6 w-6 shrink-0 rounded-full border border-[#3a1c1e] bg-[#070506] object-contain"
                        />
                      ) : (
                        <span className="h-5 w-5 shrink-0 rounded-full border border-[#3a1c1e] bg-[#190d10]" />
                      )}
                      <span className="truncate">{sub.name}</span>
                      {gemLevelLabel(sub) && (
                        <span className="ml-auto shrink-0 text-[10px] text-[#9c8985]">{gemLevelLabel(sub)}</span>
                      )}
                    </div>
                  ))
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
