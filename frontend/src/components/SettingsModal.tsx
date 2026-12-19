"use client";

import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  Download,
  ExternalLink,
  Github,
  Loader2,
  RefreshCw,
  Settings,
  X,
} from "lucide-react";
import OverlaySettingsPanel from "./OverlaySettingsPanel";
import {
  AppSettings,
  GITHUB_REPO_URL,
  UpdateResult,
  UpdateStatus,
  checkForUpdates,
  getAppSettings,
  runAppUpdate,
  setAgyModel,
  setCliFallback,
  setCliProvider,
  setOpenInAppWindow,
  setPriceCheckEnabled,
} from "@/lib/settings";
import { ModelOption, fetchAvailableModels } from "@/lib/api";

const EFFORT_ORDER: Record<string, number> = {
  low: 0,
  medium: 1,
  high: 2,
  xhigh: 3,
};

interface ModelRow {
  name: string;
  options: { id: string; effort: string }[];
}

interface ProviderGroup {
  name: string;
  models: ModelRow[];
}

function groupModels(models: ModelOption[]): ProviderGroup[] {
  const providers: ProviderGroup[] = [];
  for (const m of models) {
    const label = m.label.trim();
    const match = label.match(/^(.+?)(?:\s+\(([^)]+)\))?$/);
    const base = (match?.[1] ?? label).trim();
    const paren = (match?.[2] ?? "").trim();
    const words = base.split(/\s+/);

    let provider: string;
    let modelName: string;
    let effort: string;
    if (words.length >= 2) {
      provider = words[0];
      modelName = words.slice(1).join(" ");
      effort = paren;
    } else if (paren) {
      provider = base;
      modelName = paren;
      effort = "";
    } else {
      provider = "Other";
      modelName = base;
      effort = "";
    }

    let pGroup = providers.find((p) => p.name.toLowerCase() === provider.toLowerCase());
    if (!pGroup) {
      pGroup = { name: provider, models: [] };
      providers.push(pGroup);
    }
    let mRow = pGroup.models.find((r) => r.name.toLowerCase() === modelName.toLowerCase());
    if (!mRow) {
      mRow = { name: modelName, options: [] };
      pGroup.models.push(mRow);
    }
    mRow.options.push({ id: m.id, effort });
  }
  for (const p of providers) {
    for (const r of p.models) {
      r.options.sort(
        (a, b) =>
          (EFFORT_ORDER[a.effort.toLowerCase()] ?? 99) -
          (EFFORT_ORDER[b.effort.toLowerCase()] ?? 99)
      );
    }
  }
  return providers;
}

const IDLE_UPDATE: UpdateStatus = {
  state: "idle",
  current: null,
  latest: null,
  release_url: `${GITHUB_REPO_URL}/releases`,
  message: null,
};

interface SettingsModalProps {
  isOpen: boolean;
  onClose: () => void;
}

export default function SettingsModal({ isOpen, onClose }: SettingsModalProps) {
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [availableModels, setAvailableModels] = useState<ModelOption[]>([]);
  const [modelMenuOpen, setModelMenuOpen] = useState(false);
  const modelMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!modelMenuOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (modelMenuRef.current && !modelMenuRef.current.contains(e.target as Node)) {
        setModelMenuOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setModelMenuOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [modelMenuOpen]);

  useEffect(() => {
    if (!isOpen) setModelMenuOpen(false);
  }, [isOpen]);
  const [updateStatus, setUpdateStatus] = useState<UpdateStatus>(IDLE_UPDATE);
  const [updating, setUpdating] = useState(false);
  const [updateResult, setUpdateResult] = useState<UpdateResult | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    setError(null);
    getAppSettings()
      .then((s) => {
        if (!cancelled) setSettings(s);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load settings.");
      });
    setUpdateStatus((prev) => ({ ...prev, state: "checking", message: null }));
    checkForUpdates().then((status) => {
      if (!cancelled) setUpdateStatus(status);
    });
    return () => {
      cancelled = true;
    };
  }, [isOpen]);

  const cli = settings?.cli;
  const usesAgy = cli?.provider === "agy" || cli?.fallback === "agy";
  useEffect(() => {
    if (!isOpen || !usesAgy) return;
    let cancelled = false;
    fetchAvailableModels()
      .then((res) => {
        if (!cancelled) setAvailableModels(res.models);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [isOpen, usesAgy]);

  if (!isOpen) return null;

  const selectedModel = cli?.agy_model ?? "";

  const price = settings?.trade_price_check;
  const selectedModelLabel =
    availableModels.find((m) => m.id === selectedModel)?.label || selectedModel || "Auto (default)";
  const providerGroups = groupModels(availableModels);
  const showGroupHeaders = providerGroups.length > 1;
  const currentVersion = updateStatus.current;

  const handleRecheck = async () => {
    if (updateStatus.state === "checking" || updating) return;
    setUpdateResult(null);
    setUpdateStatus((prev) => ({ ...prev, state: "checking", message: null }));
    setUpdateStatus(await checkForUpdates(true));
  };

  const handleUpdate = async () => {
    if (updating) return;
    setUpdating(true);
    setUpdateResult(null);
    try {
      const result = await runAppUpdate();
      setUpdateResult(result);
      if (result.status === "updated" || result.status === "up_to_date") {
        setUpdateStatus((prev) => ({
          ...prev,
          state: result.restart_required ? "restart_pending" : "up_to_date",
          latest: result.version,
          release_url: result.release_url,
          message: null,
        }));
      }
    } catch (err) {
      setUpdateResult({
        status: "failed",
        method: updateStatus.mode ?? "zip",
        previous_version: currentVersion ?? "",
        version: currentVersion ?? "",
        restart_required: false,
        warnings: [],
        release_url: updateStatus.release_url,
        message: err instanceof Error ? err.message : "Update failed.",
      });
    } finally {
      setUpdating(false);
    }
  };

  const save = async (change: () => Promise<AppSettings>) => {
    if (saving) return;
    setSaving(true);
    setError(null);
    try {
      setSettings(await change());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the setting.");
    } finally {
      setSaving(false);
    }
  };

  const handleToggle = () => {
    if (price && !price.locked) void save(() => setPriceCheckEnabled(!price.enabled));
  };

  const handleToggleAppWindow = () => {
    if (settings) void save(() => setOpenInAppWindow(!settings.open_in_app_window));
  };

  const handleSelectModel = (modelId: string) => void save(() => setAgyModel(modelId));

  const cliSelectClass =
    "w-[196px] shrink-0 rounded border border-[#4a2023] bg-[#160b0d] px-2.5 py-1.5 text-xs text-[#f3e9dc] transition hover:border-[#8f2929] focus:border-[#dfba78] focus:outline-none disabled:opacity-50";

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm">
      <div className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-lg border border-[#4f2428] bg-[#0d0809] shadow-[0_24px_64px_rgba(0,0,0,0.88)]">
        <div className="flex items-center justify-between border-b border-[#2a1618] px-5 py-4">
          <div className="flex items-center gap-2.5">
            <Settings className="h-5 w-5 text-[#dfba78]" />
            <h2 className="font-display text-base font-semibold text-[#f3e9dc]">Settings</h2>
          </div>
          <button
            onClick={onClose}
            className="rounded p-1.5 text-[#9c8985] transition hover:bg-[#1d1012] hover:text-[#f3e9dc]"
            aria-label="Close"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="space-y-4 p-5">
          {cli && (
            <div className="space-y-3 rounded border border-[#3a1e20] bg-[#090607] p-4">
              <div className="flex items-center justify-between gap-4">
                <div>
                  <label htmlFor="cli-provider" className="text-sm font-semibold text-[#f3e9dc]">
                    AI CLI
                  </label>
                  <p className="mt-0.5 text-xs text-[#9c8985]">
                    Answers the chat and the overlay. Applies from your next message.
                  </p>
                </div>
                <select
                  id="cli-provider"
                  value={cli.provider}
                  disabled={saving}
                  onChange={(e) => void save(() => setCliProvider(e.target.value))}
                  className={cliSelectClass}
                >
                  {cli.options.map((o) => (
                    <option key={o.id} value={o.id} disabled={!o.installed}>
                      {o.installed ? o.label : `${o.label} (not installed)`}
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex items-center justify-between gap-4">
                <div>
                  <label htmlFor="cli-fallback" className="text-sm font-semibold text-[#f3e9dc]">
                    Fallback CLI
                  </label>
                  <p className="mt-0.5 text-xs text-[#9c8985]">
                    Takes over when the main one fails or runs out of quota.
                  </p>
                </div>
                <select
                  id="cli-fallback"
                  value={cli.fallback}
                  disabled={saving}
                  onChange={(e) => void save(() => setCliFallback(e.target.value))}
                  className={cliSelectClass}
                >
                  <option value="">None</option>
                  {cli.options
                    .filter((o) => o.id !== cli.provider)
                    .map((o) => (
                      <option key={o.id} value={o.id} disabled={!o.installed}>
                        {o.installed ? o.label : `${o.label} (not installed)`}
                      </option>
                    ))}
                </select>
              </div>
              {(cli.provider === "claude" || cli.fallback === "claude") && (
                <p className="text-[11px] leading-relaxed text-[#e9cf94]">
                  Anthropic&apos;s consumer terms do not allow Pro/Max subscriptions to be used
                  through third-party apps. Use Claude Code with API auth, or at your own risk.
                </p>
              )}
            </div>
          )}

          {usesAgy && availableModels.length > 0 && (
            <div className="rounded border border-[#3a1e20] bg-[#090607] p-4">
              <div className="flex items-center justify-between gap-4">
                <div>
                  <div className="text-sm font-semibold text-[#f3e9dc]">Antigravity model</div>
                  <p className="mt-0.5 text-xs text-[#9c8985]">
                    Used whenever agy answers, in the chat and the overlay.
                  </p>
                </div>
                <div ref={modelMenuRef} className="relative shrink-0">
                  <button
                    type="button"
                    aria-label="Select AI model"
                    aria-haspopup="listbox"
                    aria-expanded={modelMenuOpen}
                    onClick={() => setModelMenuOpen((open) => !open)}
                    className={`inline-flex min-w-[196px] max-w-[230px] items-center justify-between gap-2 rounded border bg-[#160b0d] px-2.5 py-1.5 text-xs transition ${
                      modelMenuOpen
                        ? "border-[#dfba78] text-[#f3dca4]"
                        : "border-[#4a2023] text-[#f3e9dc] hover:border-[#8f2929]"
                    }`}
                  >
                    <span className="truncate">{selectedModelLabel}</span>
                    <ChevronDown
                      className={`h-3.5 w-3.5 shrink-0 text-[#9c8985] transition-transform ${
                        modelMenuOpen ? "rotate-180 text-[#dfba78]" : ""
                      }`}
                    />
                  </button>
                  {modelMenuOpen && (
                    <div
                      role="listbox"
                      aria-label="AI models"
                      className="absolute right-0 z-20 mt-1.5 max-h-80 w-[320px] overflow-y-auto rounded border border-[#4f2428] bg-[#0d0809] py-1 shadow-[0_16px_40px_rgba(0,0,0,0.92)]"
                    >
                      <button
                        type="button"
                        role="option"
                        aria-selected={selectedModel === ""}
                        onClick={() => {
                          handleSelectModel("");
                          setModelMenuOpen(false);
                        }}
                        className={`flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-xs transition ${
                          selectedModel === ""
                            ? "bg-[#1c1508] text-[#dfba78]"
                            : "text-[#e6dfd7] hover:bg-[#1d1012] hover:text-[#f3e9dc]"
                        }`}
                      >
                        <span className="truncate">Auto (default)</span>
                        {selectedModel === "" && (
                          <Check className="h-3.5 w-3.5 shrink-0 text-[#dfba78]" />
                        )}
                      </button>

                      {providerGroups.map((group) => (
                        <div key={group.name} className="mt-1 border-t border-[#2a1618] pt-1">
                          {showGroupHeaders && (
                            <div className="px-3 py-1 text-[10px] font-semibold uppercase tracking-wider text-[#8a7672]">
                              {group.name}
                            </div>
                          )}
                          {group.models.map((row) => {
                            const hasEfforts = row.options.some((o) => o.effort !== "");
                            if (!hasEfforts && row.options.length === 1) {
                              const opt = row.options[0];
                              const active = opt.id === selectedModel;
                              return (
                                <button
                                  key={opt.id}
                                  type="button"
                                  role="option"
                                  aria-selected={active}
                                  onClick={() => {
                                    handleSelectModel(opt.id);
                                    setModelMenuOpen(false);
                                  }}
                                  className={`flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-xs transition ${
                                    active
                                      ? "bg-[#1c1508] text-[#dfba78]"
                                      : "text-[#e6dfd7] hover:bg-[#1d1012] hover:text-[#f3e9dc]"
                                  }`}
                                >
                                  <span className="truncate">{row.name}</span>
                                  {active && (
                                    <Check className="h-3.5 w-3.5 shrink-0 text-[#dfba78]" />
                                  )}
                                </button>
                              );
                            }
                            const rowActive = row.options.some((o) => o.id === selectedModel);
                            return (
                              <div
                                key={`${group.name}:${row.name}`}
                                className={`flex items-center justify-between gap-2 px-3 py-1.5 text-xs ${
                                  rowActive ? "bg-[#150f08]" : ""
                                }`}
                              >
                                <span
                                  className={`truncate ${
                                    rowActive ? "text-[#f3dca4]" : "text-[#e6dfd7]"
                                  }`}
                                >
                                  {row.name}
                                </span>
                                <div className="flex shrink-0 items-center gap-1">
                                  {row.options.map((opt) => {
                                    const active = opt.id === selectedModel;
                                    return (
                                      <button
                                        key={opt.id}
                                        type="button"
                                        role="option"
                                        aria-selected={active}
                                        onClick={() => {
                                          handleSelectModel(opt.id);
                                          setModelMenuOpen(false);
                                        }}
                                        className={`rounded border px-1.5 py-0.5 text-[10px] font-medium transition ${
                                          active
                                            ? "border-[#dfba78] bg-[#6e4a1f] text-[#f3e9dc]"
                                            : "border-[#3a1e20] bg-[#160b0d] text-[#c9b7b0] hover:border-[#8f2929] hover:text-[#f3e9dc]"
                                        }`}
                                      >
                                        {opt.effort || "Default"}
                                      </button>
                                    );
                                  })}
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {!settings && !error && (
            <div className="flex items-center gap-2 text-xs text-[#9c8985]">
              <Loader2 className="h-4 w-4 animate-spin" />
              Loading settings…
            </div>
          )}

          {price && (
            <div className="rounded border border-[#3a1e20] bg-[#090607] p-4">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <div className="text-sm font-semibold text-[#f3e9dc]">Live price check</div>
                  <p className="mt-0.5 text-xs text-[#9c8985]">
                    Lets the assistant look up current asking prices on the PoE 2 trade site. Off by
                    default. Trade search links work either way.
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={price.enabled}
                  aria-label="Live price check"
                  onClick={handleToggle}
                  disabled={price.locked || saving}
                  className={`relative mt-0.5 h-6 w-11 shrink-0 rounded-full border transition disabled:cursor-not-allowed disabled:opacity-50 ${
                    price.enabled
                      ? "border-[#dfba78] bg-[#6e4a1f]"
                      : "border-[#4a2225] bg-[#190e10]"
                  }`}
                >
                  <span
                    className={`absolute top-0.5 rounded-full bg-[#f3dca4] transition-all ${
                      price.enabled ? "left-[22px]" : "left-0.5"
                    }`}
                    style={{ height: 18, width: 18 }}
                  />
                </button>
              </div>

              <div className="mt-3 flex gap-2 rounded border border-[#7a5a1e]/60 bg-[#1c1508] px-3 py-2.5 text-xs leading-relaxed text-[#e9cf94]">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[#dfba78]" />
                <div>
                  <span className="font-semibold">Risk: </span>
                  {price.risk_note}
                </div>
              </div>

              <p className="mt-2.5 text-[11px] text-[#8a7672]">
                {price.locked
                  ? "Fixed by the TRADE_PRICE_CHECK_ENABLED environment variable this app was started with. Remove it to use this switch."
                  : `Currently ${price.enabled ? "on" : "off"}. Your choice is saved and stays until you change it.`}
              </p>
            </div>
          )}

          {settings && (
            <div className="rounded border border-[#3a1e20] bg-[#090607] p-4">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <div className="text-sm font-semibold text-[#f3e9dc]">
                    Open in standalone window
                  </div>
                  <p className="mt-0.5 text-xs text-[#9c8985]">
                    When on, the shortcut opens Chrome or Edge without tabs or an address bar. Turn
                    off to open in your default browser. Applies next time you launch the app.
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={settings.open_in_app_window}
                  aria-label="Open in standalone window"
                  onClick={handleToggleAppWindow}
                  disabled={saving}
                  className={`relative mt-0.5 h-6 w-11 shrink-0 rounded-full border transition disabled:cursor-not-allowed disabled:opacity-50 ${
                    settings.open_in_app_window
                      ? "border-[#dfba78] bg-[#6e4a1f]"
                      : "border-[#4a2225] bg-[#190e10]"
                  }`}
                >
                  <span
                    className={`absolute top-0.5 rounded-full bg-[#f3dca4] transition-all ${
                      settings.open_in_app_window ? "left-[22px]" : "left-0.5"
                    }`}
                    style={{ height: 18, width: 18 }}
                  />
                </button>
              </div>
            </div>
          )}

          <OverlaySettingsPanel />

          {error && (
            <div className="rounded border border-[#8f2929]/60 bg-[#240d0f] px-3 py-2 text-xs text-[#f2a7a7]">
              {error}
            </div>
          )}
        </div>

        <div className="space-y-2 border-t border-[#2a1618] px-5 py-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex min-w-0 flex-wrap items-center gap-2 text-xs">
              <span className="text-[#9c8985]">
                Path of Assistant{currentVersion ? ` v${currentVersion}` : ""}
              </span>
              {updateStatus.state === "checking" && (
                <span className="inline-flex items-center gap-1 text-[#8a7672]">
                  <Loader2 className="h-3 w-3 animate-spin" />
                  Checking…
                </span>
              )}
              {updateStatus.state === "up_to_date" && (
                <span className="inline-flex items-center gap-1 text-emerald-400">
                  <CheckCircle2 className="h-3 w-3" />
                  Up to date
                </span>
              )}
              {updateStatus.state === "update_available" && updateStatus.latest && (
                <a
                  href={updateStatus.release_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 rounded border border-[#7a5a1e]/70 bg-[#1c1508] px-1.5 py-0.5 text-[11px] font-medium text-[#e9cf94] transition hover:border-[#dfba78]"
                >
                  v{updateStatus.latest} available
                  <ExternalLink className="h-2.5 w-2.5" />
                </a>
              )}
              {updateStatus.state === "restart_pending" && (
                <span className="text-[#e9cf94]">
                  {updateStatus.latest ? `v${updateStatus.latest} installed, ` : ""}restart to finish
                </span>
              )}
              {updateStatus.state === "error" && updateStatus.message && (
                <span className="text-[#8a7672]">{updateStatus.message}</span>
              )}
            </div>

            <div className="flex shrink-0 items-center gap-3">
              {updateStatus.state === "update_available" && (
                <button
                  type="button"
                  onClick={handleUpdate}
                  disabled={updating}
                  className="inline-flex items-center gap-1 rounded border border-[#dfba78]/80 bg-[#6e4a1f] px-2 py-1 text-[11px] font-semibold text-[#f3e9dc] transition hover:bg-[#845a25] disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {updating ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <Download className="h-3 w-3" />
                  )}
                  {updating ? "Updating…" : "Update"}
                </button>
              )}
              <button
                type="button"
                onClick={handleRecheck}
                disabled={updateStatus.state === "checking" || updating}
                title="Check for updates"
                aria-label="Check for updates"
                className="inline-flex items-center gap-1 text-xs text-[#9c8985] transition hover:text-[#dfba78] disabled:opacity-50"
              >
                <RefreshCw
                  className={`h-3 w-3 ${updateStatus.state === "checking" ? "animate-spin" : ""}`}
                />
                Check
              </button>
              <a
                href={GITHUB_REPO_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 text-xs font-medium text-[#dfba78] transition hover:text-[#f3dca4]"
              >
                <Github className="h-3.5 w-3.5" />
                GitHub
                <ExternalLink className="h-3 w-3" />
              </a>
            </div>
          </div>

          {updateResult && (
            <div
              className={`rounded border px-3 py-2 text-[11px] leading-relaxed ${
                updateResult.status === "updated" || updateResult.status === "up_to_date"
                  ? "border-emerald-800/60 bg-emerald-950/30 text-emerald-200"
                  : "border-[#8f2929]/60 bg-[#240d0f] text-[#f2a7a7]"
              }`}
            >
              <div>{updateResult.message}</div>
              {updateResult.warnings.map((w) => (
                <div key={w} className="mt-1 text-[#e9cf94]">
                  {w}
                </div>
              ))}
              {(updateResult.status === "failed" || updateResult.warnings.length > 0) && (
                <a
                  href={updateResult.release_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="mt-1 inline-flex items-center gap-1 font-medium text-[#dfba78] underline underline-offset-2 hover:text-[#f3dca4]"
                >
                  Open release page
                  <ExternalLink className="h-2.5 w-2.5" />
                </a>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
