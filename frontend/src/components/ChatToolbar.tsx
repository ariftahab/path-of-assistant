"use client";

import { ReactNode } from "react";
import {
  ClipboardPaste,
  Coins,
  Search,
  Undo2,
  Waypoints,
} from "lucide-react";

interface ChatToolbarProps {
  hasBuild: boolean;
  localChanges: number;
  undoing: boolean;
  onCompareItem: () => void;
  onUndo: () => void;
  /** Start a question in the input box for the player to finish. */
  onPrefill: (text: string) => void;
}

/** Item and build questions, one click away from the chat input. */
export default function ChatToolbar(props: ChatToolbarProps) {
  const icon = "h-3.5 w-3.5 shrink-0 text-[#dfba78]";
  const tool = (label: string, title: string, glyph: ReactNode, onClick: () => void, disabled = false) => (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      title={title}
      className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-[#3f2023] bg-[#140b0c] px-2.5 py-1 text-[11px] font-medium text-[#e6dfd7] transition hover:border-[#dfba78] disabled:opacity-40"
    >
      {glyph}
      {label}
    </button>
  );
  return (
    <div className="mb-2 flex flex-wrap gap-1.5" role="toolbar" aria-label="Chat tools">
      {tool(
        "Compare item",
        props.hasBuild ? "Compare an item with your equipped gear in PoB2" : "Show an item's exact stats",
        <ClipboardPaste className={icon} />,
        props.onCompareItem
      )}
      {tool(
        "Price check",
        "Ask what an item is worth",
        <Coins className={icon} />,
        () => props.onPrefill("How much is this worth right now? ")
      )}
      {tool(
        "Trade search",
        "Get a ready trade site link",
        <Search className={icon} />,
        () => props.onPrefill("Find me a trade search link for: ")
      )}
      {tool(
        "Passive path",
        "Shortest way to a passive node",
        <Waypoints className={icon} />,
        () => props.onPrefill("What is the shortest passive tree path to: ")
      )}
      {props.localChanges > 0 &&
        tool(
          `Undo equipped (${props.localChanges})`,
          "Discard the items marked as equipped here",
          <Undo2 className={icon} />,
          props.onUndo,
          props.undoing
        )}
    </div>
  );
}
