"use client";

import { useEffect, useRef, useState } from "react";
import { ExternalLink, FileArchive, Loader2, Trash2, Upload, X } from "lucide-react";
import {
  ItemAnalyzerTarget,
  ItemAnalyzerTargetStage,
  deleteAnalyzerTarget,
  parseAnalyzerTarget,
  saveAnalyzerTarget,
} from "@/lib/api";

interface ItemAnalyzerTargetModalProps {
  isOpen: boolean;
  sessionId: string | null;
  currentTarget: ItemAnalyzerTarget | null;
  onClose: () => void;
  onSaved: (target: ItemAnalyzerTarget | null) => void;
}

const MAX_FILE_BYTES = 5_000_000;

function stageForTarget(target: ItemAnalyzerTarget | null): ItemAnalyzerTargetStage | null {
  if (!target) return null;
  return target.stages.find((s) => s.id === target.selected_stage_id) || target.stages[0] || null;
}

function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const res = String(reader.result || "");
      resolve(res.includes(",") ? res.slice(res.indexOf(",") + 1) : res);
    };
    reader.onerror = () => reject(new Error("Could not read the selected file."));
    reader.readAsDataURL(file);
  });
}

export default function ItemAnalyzerTargetModal({
  isOpen,
  sessionId,
  currentTarget,
  onClose,
  onSaved,
}: ItemAnalyzerTargetModalProps) {
  const [preview, setPreview] = useState<ItemAnalyzerTarget | null>(null);
  const [suggestedStageId, setSuggestedStageId] = useState<string | null>(null);
  const [stageId, setStageId] = useState<string | null>(null);
  const [uploadName, setUploadName] = useState("");
  const [uploadBase64, setUploadBase64] = useState("");
  const [parsing, setParsing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    setPreview(null);
    setSuggestedStageId(null);
    setStageId(null);
    setUploadName("");
    setUploadBase64("");
    setParsing(false);
    setSaving(false);
    setRemoving(false);
    setError(null);
  }, [isOpen]);

  if (!isOpen) return null;

  const currentStage = stageForTarget(currentTarget);
  const previewStage = preview
    ? preview.stages.find((s) => s.id === stageId) || preview.stages[0] || null
    : null;

  const handleFile = async (file: File | null | undefined) => {
    if (!file || parsing) return;
    setError(null);
    if (file.size > MAX_FILE_BYTES) {
      setError("That file is too large (max 5 MB).");
      return;
    }
    setParsing(true);
    try {
      const b64 = await readFileAsBase64(file);
      const res = await parseAnalyzerTarget(file.name, b64, sessionId);
      setPreview(res.target);
      setSuggestedStageId(res.suggested_stage_id);
      setStageId(res.suggested_stage_id || res.target.stages[0]?.id || null);
      setUploadName(file.name);
      setUploadBase64(b64);
    } catch (err) {
      setPreview(null);
      setError(err instanceof Error ? err.message : "Could not read the build target.");
    } finally {
      setParsing(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  };

  const handleSave = async () => {
    if (!preview || !previewStage || !uploadBase64 || !uploadName || !sessionId || saving) return;
    setSaving(true);
    setError(null);
    try {
      const res = await saveAnalyzerTarget(sessionId, uploadName, uploadBase64, previewStage.id);
      onSaved(res.target);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the target.");
    } finally {
      setSaving(false);
    }
  };

  const handleRemove = async () => {
    if (!sessionId || removing) return;
    setRemoving(true);
    setError(null);
    try {
      await deleteAnalyzerTarget(sessionId);
      onSaved(null);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not remove the target.");
    } finally {
      setRemoving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Item Analyzer target build"
        className="flex max-h-[90vh] w-full max-w-3xl flex-col rounded-lg border border-[#4f2428] bg-[#0d0809] shadow-[0_24px_64px_rgba(0,0,0,0.88)]"
      >
        <div className="flex items-center justify-between border-b border-[#2a1618] px-5 py-4">
          <div className="flex items-center gap-2.5">
            <FileArchive className="h-5 w-5 text-[#dfba78]" />
            <div>
              <h2 className="font-display text-base font-semibold text-[#f3e9dc]">
                Item Analyzer Target
              </h2>
              <p className="text-xs text-[#9c8985]">
                Upload the .build or Mobalytics .zip you want your equipped gear compared against.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1.5 text-[#9c8985] transition hover:bg-[#1d1012] hover:text-[#f3e9dc]"
            aria-label="Close"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-5 text-xs">
          {error && (
            <div className="rounded border border-[#8f2929]/60 bg-[#240d0f] px-3 py-2 text-xs text-[#f2a7a7]">
              {error}
            </div>
          )}

          {!preview && (
            <>
              {currentTarget && (
                <div className="rounded border border-[#3a1e20] bg-[#0e0809] p-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="text-[10px] font-bold uppercase tracking-wide text-[#8a7a5a]">
                        Current target
                      </div>
                      <div className="mt-0.5 text-sm font-semibold text-[#f3e9dc]">
                        {currentTarget.name}
                      </div>
                      <div className="mt-1 text-[11px] text-[#9c8985]">
                        {currentStage?.name || "No stage selected"} ·{" "}
                        {currentTarget.ascendancy_name || currentTarget.ascendancy || "Unknown ascendancy"} ·{" "}
                        {currentTarget.source === "mobalytics_zip" ? "Mobalytics zip" : ".build file"}
                      </div>
                      {currentTarget.link && (
                        <a
                          href={currentTarget.link}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="mt-1 inline-flex max-w-full items-center gap-1 truncate text-[11px] text-[#e2b66d] hover:underline"
                        >
                          <span className="truncate">{currentTarget.link}</span>
                          <ExternalLink className="h-3 w-3 shrink-0" />
                        </a>
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={() => void handleRemove()}
                      disabled={removing}
                      className="inline-flex items-center gap-1.5 rounded border border-[#4a2225] bg-[#190e10] px-2.5 py-1.5 text-[11px] font-medium text-[#f2a7a7] transition hover:border-[#9a2c2c] disabled:opacity-50"
                    >
                      {removing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}
                      Remove target
                    </button>
                  </div>
                </div>
              )}

              <div
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => {
                  e.preventDefault();
                  void handleFile(e.dataTransfer.files?.[0]);
                }}
                className="rounded border border-dashed border-[#5c4527]/80 bg-[#100b0a] px-5 py-6 text-center"
              >
                <input
                  ref={inputRef}
                  type="file"
                  accept=".zip,.build,.json,application/zip,application/json"
                  className="hidden"
                  onChange={(e) => void handleFile(e.target.files?.[0])}
                />
                <Upload className="mx-auto h-6 w-6 text-[#dfba78]" />
                <div className="mt-2 text-sm font-semibold text-[#f3e9dc]">
                  {currentTarget ? "Upload a replacement target" : "Upload your build target"}
                </div>
                <p className="mx-auto mt-1 max-w-lg text-[11px] leading-relaxed text-[#9c8985]">
                  Drop a <strong className="text-[#dfba78]">.build</strong> file from your build planner
                  (poe-vault / PoE.ninja) or a{" "}
                  <strong className="text-[#dfba78]">Mobalytics .zip</strong> with stage .build files.
                  Your current Path of Building 2 character stays separate — this file only describes
                  the gear target.
                </p>
                <button
                  type="button"
                  onClick={() => inputRef.current?.click()}
                  disabled={parsing || !sessionId}
                  className="mt-4 inline-flex items-center gap-1.5 rounded border border-[#7a5828] bg-[#1e130b] px-3.5 py-2 text-xs font-semibold text-[#f3dca4] transition hover:border-[#dfba78] disabled:opacity-50"
                >
                  {parsing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
                  {parsing ? "Reading target..." : "Choose .build or .zip"}
                </button>
              </div>
            </>
          )}

          {preview && previewStage && (
            <>
              <div className="rounded border border-[#3a1e20] bg-[#0e0809] p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="text-sm font-semibold text-[#f3e9dc]">{preview.name}</div>
                    <div className="mt-1 text-[11px] text-[#9c8985]">
                      {preview.ascendancy_name || preview.ascendancy || "Unknown ascendancy"} ·{" "}
                      {preview.source === "mobalytics_zip" ? "Mobalytics zip" : ".build file"} ·{" "}
                      {preview.stages.length} {preview.stages.length === 1 ? "stage" : "stages"}
                      {preview.author ? ` · by ${preview.author}` : ""}
                    </div>
                    {preview.link && (
                      <a
                        href={preview.link}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="mt-1 inline-flex max-w-full items-center gap-1 truncate text-[11px] text-[#e2b66d] hover:underline"
                      >
                        <span className="truncate">{preview.link}</span>
                        <ExternalLink className="h-3 w-3 shrink-0" />
                      </a>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setPreview(null);
                      setError(null);
                    }}
                    className="rounded border border-[#3a1e20] bg-[#130a0b] px-2.5 py-1 text-[11px] text-[#d1c5be] hover:border-[#7a2a2e]"
                  >
                    Choose another file
                  </button>
                </div>

                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <label className="text-[11px] font-semibold text-[#b8a5a1]">Build stage</label>
                  {preview.stages.length > 1 ? (
                    <select
                      value={stageId || ""}
                      onChange={(e) => setStageId(e.target.value)}
                      className="rounded border border-[#4a2225] bg-[#070506] px-2.5 py-1.5 text-xs text-[#f3e9dc] focus:border-[#9a2c2c] focus:outline-none"
                    >
                      {preview.stages.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.name}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <span className="rounded border border-[#3a1e20] bg-[#130a0b] px-2.5 py-1.5 text-xs text-[#f3e9dc]">
                      {previewStage.name}
                    </span>
                  )}
                  {preview.stages.length > 1 && stageId && stageId === suggestedStageId && (
                    <span className="text-[10px] text-[#8a7a5a]">
                      suggested from your character level
                    </span>
                  )}
                </div>
              </div>

              <div className="rounded border border-[#2c1618] bg-[#090607] p-3 text-[11px] text-[#b8a5a1]">
                <div className="font-semibold text-[#dfba78]">Target skills</div>
                <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1">
                  {previewStage.skills.length ? (
                    previewStage.skills.map((sk) => (
                      <span key={sk.id}>
                        <span className="text-[#f3e9dc]">{sk.name}</span>
                        {sk.supports.length > 0 && (
                          <span className="text-[#8a7a5a]">
                            {" "}
                            ({sk.supports.map((sp) => sp.name).join(", ")})
                          </span>
                        )}
                      </span>
                    ))
                  ) : (
                    <span className="text-[#8a7a5a]">No skills in this export</span>
                  )}
                </div>
                {previewStage.passives_count > 0 && (
                  <div className="mt-1 text-[10px] text-[#8a7a5a]">
                    {previewStage.passives_count} passive entries included
                  </div>
                )}
              </div>

              {preview.description_notes.length > 0 && (
                <div className="rounded border border-[#2c1618] bg-[#090607] p-3 text-[11px] leading-relaxed text-[#b8a5a1]">
                  <div className="font-semibold text-[#dfba78]">Other target notes</div>
                  <div className="mt-1 space-y-1">
                    {preview.description_notes.map((note, i) => (
                      <div key={i}>{note}</div>
                    ))}
                  </div>
                </div>
              )}

              <div>
                <div className="mb-2 text-[11px] font-semibold text-[#dfba78]">
                  Extracted equipment targets ({Object.keys(previewStage.slots).length})
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  {Object.values(previewStage.slots).map((slot) => (
                    <div
                      key={slot.slot}
                      className="rounded border border-[#2c1618] bg-[#0e0809] p-3 text-[11px]"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-[#f3e9dc]">{slot.slot_label}</span>
                        {slot.level_interval && (
                          <span className="text-[10px] text-[#8a7a5a]">
                            lvl {slot.level_interval[0]}+
                          </span>
                        )}
                      </div>
                      {slot.unique_name && (
                        <div className="mt-1 text-[#f29f4b]">Unique: {slot.unique_name}</div>
                      )}
                      {slot.base_hint && (
                        <div className="mt-1 text-[#9cc4e4]">Base: {slot.base_hint}</div>
                      )}
                      {slot.priorities.length > 0 && (
                        <ol className="mt-1.5 space-y-0.5 text-[#d5eaf2]">
                          {slot.priorities.map((p) => (
                            <li key={p.rank}>
                              <span className="text-[#dfba78]">{p.rank}.</span> {p.text}
                              {p.optional && (
                                <span className="ml-1 text-[10px] text-[#8a7a5a]">(optional)</span>
                              )}
                            </li>
                          ))}
                        </ol>
                      )}
                      {slot.notes.length > 0 && (
                        <div className="mt-1.5 space-y-1 text-[10px] leading-relaxed text-[#9c8985]">
                          {slot.notes.map((note, i) => (
                            <div key={i}>{note}</div>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            </>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-end gap-2.5 border-t border-[#2a1618] px-5 py-3.5">
          {preview ? (
            <>
              <button
                type="button"
                onClick={() => {
                  setPreview(null);
                  setError(null);
                }}
                className="rounded border border-[#3a1e20] bg-[#130a0b] px-3.5 py-2 text-xs text-[#d1c5be] hover:border-[#7a2a2e]"
              >
                Back
              </button>
              <button
                type="button"
                onClick={() => void handleSave()}
                disabled={saving || !previewStage || !sessionId}
                className="inline-flex items-center gap-1.5 rounded bg-gradient-to-r from-[#8f2626] to-[#b53535] px-4 py-2 text-xs font-semibold text-white shadow-[0_0_14px_rgba(181,53,53,0.3)] hover:brightness-110 disabled:opacity-50"
              >
                {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {saving ? "Saving target..." : "Use this target"}
              </button>
            </>
          ) : (
            <button
              type="button"
              onClick={onClose}
              className="rounded border border-[#3a1e20] bg-[#130a0b] px-3.5 py-2 text-xs text-[#d1c5be] hover:border-[#7a2a2e]"
            >
              Close
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
