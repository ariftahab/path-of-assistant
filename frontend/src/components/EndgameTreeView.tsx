"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Loader2, Minus, Plus, RotateCcw, Sparkles } from "lucide-react";
import { type EndgameTreeBranch, type EndgameTreeNode, type EndgameTrees, getEndgameTrees, saveEndgameTree } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

export type EndgameTreeName = keyof EndgameTrees;

interface EndgameTreeViewProps {
  tree: EndgameTreeName;
  onAskAI: (prompt: string) => void;
  askAIDisabled?: boolean;
}

interface View {
  x: number;
  y: number;
  w: number;
  h: number;
}

const RADIUS = { keystone: 62, notable: 52, small: 34 };
const BRANCH_KEY = "poa_endgame_branch_v1";

function neighbours(branch: EndgameTreeBranch): Map<number, number[]> {
  const map = new Map<number, number[]>(branch.nodes.map((n) => [n.id, []]));
  for (const [a, b] of branch.links) {
    map.get(a)?.push(b);
    map.get(b)?.push(a);
  }
  return map;
}

/** The passives to take to get to `target`, itself included. */
function wayTo(links: Map<number, number[]>, from: Set<number>, target: number): number[] {
  const before = new Map<number, number>();
  const todo = [...from];
  for (let i = 0; i < todo.length; i++) {
    for (const next of links.get(todo[i]) ?? []) {
      if (from.has(next) || before.has(next)) continue;
      before.set(next, todo[i]);
      todo.push(next);
    }
  }
  if (!before.has(target)) return [];
  const way = [];
  for (let at = target; !from.has(at); at = before.get(at)!) way.unshift(at);
  return way;
}

/** What stays connected to the start. */
function connected(links: Map<number, number[]>, start: number, taken: Set<number>): number[] {
  const seen = new Set([start]);
  for (const at of seen) for (const next of links.get(at) ?? []) if (taken.has(next)) seen.add(next);
  seen.delete(start);
  return [...seen];
}

function wholeTree(branch: EndgameTreeBranch): View {
  const xs = branch.nodes.map((n) => n.x);
  const ys = branch.nodes.map((n) => n.y);
  const x = Math.min(...xs) - 160;
  const y = Math.min(...ys) - 160;
  return { x, y, w: Math.max(...xs) + 160 - x, h: Math.max(...ys) + 160 - y };
}

/** The Atlas trees or the Genesis Tree. Ticked passives are kept, so that the chat plans on from them. */
export default function EndgameTreeView({ tree, onAskAI, askAIDisabled = false }: EndgameTreeViewProps) {
  const { lang, t } = useI18n();
  const [trees, setTrees] = useState<EndgameTrees | null>(null);
  const [failed, setFailed] = useState(false);
  const [picked, setPicked] = useState<Partial<Record<EndgameTreeName, string>>>({});
  const [shown, setShown] = useState<EndgameTreeNode | null>(null);
  const [view, setView] = useState<View | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const dragRef = useRef<{ x: number; y: number; moved: boolean } | null>(null);
  const savingRef = useRef<Promise<unknown>>(Promise.resolve());

  useEffect(() => {
    let cancelled = false;
    getEndgameTrees(lang)
      .then((data) => !cancelled && (setTrees(data), setFailed(false)))
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
    };
  }, [lang]);

  useEffect(() => {
    try {
      setPicked(JSON.parse(window.localStorage.getItem(BRANCH_KEY) || "{}"));
    } catch {
      // The first branch is shown
    }
  }, []);

  const branches = trees?.[tree].branches;
  const branch = branches?.find((b) => b.branch === picked[tree]) ?? branches?.[0];
  const links = useMemo(() => (branch ? neighbours(branch) : new Map<number, number[]>()), [branch]);
  const taken = useMemo(() => new Set(branch?.taken), [branch]);
  const preview = useMemo(
    () =>
      branch && shown && !shown.free && !taken.has(shown.id) && shown.id !== branch.start
        ? wayTo(links, new Set([branch.start, ...taken]), shown.id)
        : [],
    [branch, links, shown, taken]
  );
  const onWay = useMemo(() => new Set(preview), [preview]);
  const byId = useMemo(() => new Map(branch?.nodes.map((n) => [n.id, n])), [branch]);
  const branchKey = `${tree}/${branch?.branch}`;

  useEffect(() => {
    setView(null);
    setShown(null);
  }, [branchKey]);

  const box = view ?? (branch ? wholeTree(branch) : { x: 0, y: 0, w: 1, h: 1 });

  const zoom = useCallback(
    (factor: number) => {
      if (!branch) return;
      const all = wholeTree(branch);
      setView((old) => {
        const now = old ?? all;
        const w = Math.min(all.w * 1.2, Math.max(700, now.w * factor));
        const h = (w / now.w) * now.h;
        return { x: now.x + (now.w - w) / 2, y: now.y + (now.h - h) / 2, w, h };
      });
    },
    [branch]
  );

  // React's own wheel handler cannot keep the page from scrolling
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      zoom(e.deltaY > 0 ? 1.15 : 0.87);
    };
    svg.addEventListener("wheel", onWheel, { passive: false });
    return () => svg.removeEventListener("wheel", onWheel);
  }, [zoom]);

  const pick = (name: string) => {
    const next = { ...picked, [tree]: name };
    setPicked(next);
    window.localStorage.setItem(BRANCH_KEY, JSON.stringify(next));
  };

  const save = (nextTaken: number[], points: number | null) => {
    if (!trees || !branch) return;
    const { branch: name } = branch;
    setTrees({
      ...trees,
      [tree]: {
        ...trees[tree],
        branches: trees[tree].branches.map((b) => (b.branch === name ? { ...b, taken: nextTaken, points } : b)),
      },
    });
    // One after the other: the last click has to be the one that stays
    savingRef.current = savingRef.current
      .then(() => saveEndgameTree(tree, name, nextTaken, points))
      .then(() => setFailed(false))
      .catch(() => setFailed(true));
  };

  const toggle = (node: EndgameTreeNode) => {
    if (!branch || node.free || node.id === branch.start) return;
    const next = taken.has(node.id)
      ? connected(links, branch.start, new Set([...taken].filter((id) => id !== node.id)))
      : [...taken, ...wayTo(links, new Set([branch.start, ...taken]), node.id)];
    const left = branch.points === null ? null : Math.max(0, branch.points - (next.length - taken.size));
    save(next, left);
  };

  if (!branch || !trees || !branches) {
    return (
      <div className="flex h-60 items-center justify-center gap-2 rounded-xl border border-[#2c1517] bg-[#040406] text-xs text-[#dfba78]">
        {failed ? t("et.failed") : <Loader2 className="h-4 w-4 animate-spin" />}
      </div>
    );
  }

  const title = (b: EndgameTreeBranch) => b.title ?? t("et.all_maps");
  const nameOf = (node: EndgameTreeNode) => node.local_name || node.name;
  const control =
    "flex h-8 w-8 items-center justify-center rounded-md border border-[#3a1e20] bg-[#160d10]/90 text-[#f3e9dc] transition hover:border-[#dfba78]";

  return (
    <div className="space-y-2.5" data-endgame-tree={branchKey}>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label={trees[tree].title}>
        {branches.map((b) => (
          <button
            key={b.branch}
            type="button"
            aria-pressed={b === branch}
            onClick={() => pick(b.branch)}
            className={`rounded border px-2.5 py-1 text-xs transition ${
              b === branch
                ? "border-[#7a5828] bg-[#1e130b] text-[#f3dca4]"
                : "border-[#2c1618] bg-[#0d0809] text-[#b8a5a1] hover:text-[#f3e9dc]"
            }`}
          >
            {title(b)}
            {b.taken.length > 0 && <span className="ml-1.5 text-[#dfba78]">{b.taken.length}</span>}
          </button>
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-[#d6c9bf]">
        <span className="font-semibold text-[#f3dca4]">{t("et.taken", { n: branch.taken.length })}</span>
        <label className="flex items-center gap-2">
          {t("et.points_left")}
          <input
            type="number"
            min={0}
            max={200}
            value={branch.points ?? ""}
            onChange={(e) => {
              const n = Number.parseInt(e.target.value, 10);
              save(branch.taken, Number.isNaN(n) ? null : Math.min(200, Math.max(0, n)));
            }}
            className="w-16 rounded border border-[#3a2224] bg-[#140a0b] px-2 py-1 text-[#f3e9dc]"
          />
        </label>
        {branch.taken.length > 0 && (
          <button
            type="button"
            onClick={() => save([], branch.points === null ? null : Math.min(200, branch.points + branch.taken.length))}
            className="inline-flex items-center gap-1 text-[#b49f99] transition hover:text-rose-200"
          >
            <RotateCcw className="h-3 w-3" />
            {t("et.clear")}
          </button>
        )}
        <button
          type="button"
          disabled={askAIDisabled}
          onClick={() => onAskAI(t("et.q", { tree: trees[tree].title, branch: title(branch) }))}
          className="ml-auto inline-flex items-center gap-1.5 rounded-md border border-[#c94648] bg-gradient-to-b from-[#b83335] to-[#9e2a2b] px-3 py-1.5 font-semibold text-[#fff8f0] transition hover:from-[#c93d3f] hover:to-[#ab2d2f] disabled:opacity-50"
        >
          <Sparkles className="h-3.5 w-3.5" />
          {t("et.ask")}
        </button>
      </div>
      {failed && <div className="text-xs text-rose-300">{t("et.failed")}</div>}

      <div className="relative h-[clamp(340px,calc(100vh-420px),560px)] overflow-hidden rounded-xl border border-[#2c1517] bg-[#040406]">
        <div className="absolute left-3 top-3 z-10 flex flex-col gap-1.5">
          <button type="button" className={control} title={t("tree.zoom_in")} aria-label={t("tree.zoom_in")} onClick={() => zoom(0.78)}>
            <Plus className="h-4 w-4" />
          </button>
          <button type="button" className={control} title={t("tree.zoom_out")} aria-label={t("tree.zoom_out")} onClick={() => zoom(1.28)}>
            <Minus className="h-4 w-4" />
          </button>
        </div>
        <svg
          ref={svgRef}
          viewBox={`${box.x} ${box.y} ${box.w} ${box.h}`}
          className="h-full w-full cursor-grab select-none active:cursor-grabbing"
          onPointerDown={(e) => {
            dragRef.current = { x: e.clientX, y: e.clientY, moved: false };
          }}
          onPointerMove={(e) => {
            const drag = dragRef.current;
            if (!drag || !(e.buttons & 1)) return;
            const dx = e.clientX - drag.x;
            const dy = e.clientY - drag.y;
            if (!drag.moved && Math.hypot(dx, dy) < 4) return;
            const size = e.currentTarget.getBoundingClientRect();
            const scale = Math.max(box.w / size.width, box.h / size.height);
            dragRef.current = { x: e.clientX, y: e.clientY, moved: true };
            setView({ ...box, x: box.x - dx * scale, y: box.y - dy * scale });
          }}
        >
          {branch.links.map(([a, b]) => {
            const from = byId.get(a)!;
            const to = byId.get(b)!;
            const has = (id: number) => taken.has(id) || id === branch.start;
            const both = has(a) && has(b);
            const way = !both && (onWay.has(a) || has(a)) && (onWay.has(b) || has(b));
            return (
              <line
                key={`${a}-${b}`}
                x1={from.x}
                y1={from.y}
                x2={to.x}
                y2={to.y}
                stroke={both ? "#fbbf24" : way ? "#34d399" : "rgba(146, 126, 106, 0.4)"}
                strokeWidth={both || way ? 16 : 9}
                strokeDasharray={from.free || to.free ? "24 20" : undefined}
              />
            );
          })}
          {branch.nodes.map((node) => {
            const isStart = node.id === branch.start;
            const has = taken.has(node.id);
            const r = isStart ? 50 : RADIUS[node.kind];
            return (
              <g
                key={node.id}
                role={isStart || node.free ? undefined : "button"}
                tabIndex={isStart || node.free ? undefined : 0}
                aria-pressed={isStart || node.free ? undefined : has}
                aria-label={nameOf(node)}
                className={isStart || node.free ? "outline-none" : "cursor-pointer outline-none"}
                onPointerEnter={() => !isStart && setShown(node)}
                onFocus={() => setShown(node)}
                onClick={() => !dragRef.current?.moved && toggle(node)}
                onKeyDown={(e) => {
                  if (e.key !== "Enter" && e.key !== " ") return;
                  e.preventDefault();
                  toggle(node);
                }}
              >
                {/* Easier to hit than what is drawn; the nearest two passives are 155 apart */}
                <circle cx={node.x} cy={node.y} r={77} fill="transparent" />
                <circle
                  cx={node.x}
                  cy={node.y}
                  r={r}
                  fill={has ? "#fbbf24" : onWay.has(node.id) ? "#065f46" : isStart ? "#7f1d1d" : node.kind === "small" ? "#2a2522" : "#3f2d18"}
                  stroke={
                    shown?.id === node.id
                      ? "#ffffff"
                      : has
                        ? "#fff3c4"
                        : onWay.has(node.id)
                          ? "#34d399"
                          : node.kind === "keystone"
                            ? "#e2b66d"
                            : "#8c7355"
                  }
                  strokeWidth={node.kind === "keystone" ? 16 : 10}
                />
              </g>
            );
          })}
        </svg>
      </div>

      {/* Below the map, so that it never covers a passive */}
      <div className="min-h-[92px] rounded-lg border border-[#352022] bg-[#110809] p-3 text-[12px] leading-snug text-[#efe6da]">
        {shown ? (
          <>
            <div className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-display text-sm font-semibold text-[#f3dca4]">{nameOf(shown)}</span>
              {shown.local_name && <span className="text-[11px] text-[#a69590]">({shown.name})</span>}
              {shown.free && <span className="text-[11px] text-emerald-300">{t("et.free")}</span>}
              {preview.length > 0 && <span className="text-[11px] text-emerald-300">{t("et.cost", { n: preview.length })}</span>}
            </div>
            {shown.stats.map((line) => (
              <div key={line} className="mt-1 whitespace-pre-line">
                {line}
              </div>
            ))}
            {shown.choose_one.length > 0 && (
              <div className="mt-1.5 text-[#d6c9bf]">
                <span className="text-[#a69590]">{t("et.choose_one")}</span>
                <ul className="mt-0.5 space-y-0.5">
                  {shown.choose_one.map((option) => (
                    <li key={option.name}>
                      <span className="text-[#f2d291]">{option.name}</span> {option.stats.join(" · ")}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </>
        ) : (
          <span className="text-[#a69590]">{t("et.hint")}</span>
        )}
      </div>
    </div>
  );
}
