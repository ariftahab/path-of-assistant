"use client";

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  ExternalLink,
  Github,
  Heart,
  Loader2,
  RefreshCw,
  RotateCw,
  Settings,
  X,
} from "lucide-react";
import CliModelPicker from "./CliModelPicker";
import OverlaySettingsPanel from "./OverlaySettingsPanel";
import {
  AppSettings,
  GITHUB_REPO_URL,
  SUPPORT_URL,
  UpdateResult,
  UpdateStatus,
  checkForUpdates,
  getAppSettings,
  restartApp,
  runAppUpdate,
  setCliFallback,
  setCliModel,
  setCliProvider,
  setOpenInAppWindow,
  setPriceCheckEnabled,
  waitForServerRestart,
} from "@/lib/settings";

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
  const [updateStatus, setUpdateStatus] = useState<UpdateStatus>(IDLE_UPDATE);
  const [updating, setUpdating] = useState(false);
  const [restarting, setRestarting] = useState(false);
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

  if (!isOpen) return null;

  const price = settings?.trade_price_check;
  const currentVersion = updateStatus.current;

  const handleRecheck = async () => {
    if (updateStatus.state === "checking" || updating || restarting) return;
    setUpdateResult(null);
    setUpdateStatus((prev) => ({ ...prev, state: "checking", message: null }));
    setUpdateStatus(await checkForUpdates(true));
  };

  const handleRestart = async () => {
    if (restarting || updating) return;
    setRestarting(true);
    setUpdateResult({
      status: "updated",
      method: updateStatus.mode ?? "zip",
      previous_version: currentVersion ?? "",
      version: updateStatus.latest ?? currentVersion ?? "",
      restart_required: true,
      can_restart: true,
      warnings: [],
      release_url: updateStatus.release_url,
      message: "Restarting Path of Assistant… This window will reload automatically.",
    });
    try {
      const { target_version } = await restartApp();
      const ready = await waitForServerRestart(currentVersion, target_version);
      if (ready) {
        window.location.reload();
        return;
      }
      throw new Error("Restart timed out. Close this window and open Path of Assistant again.");
    } catch (err) {
      setRestarting(false);
      setUpdateResult({
        status: "failed",
        method: updateStatus.mode ?? "zip",
        previous_version: currentVersion ?? "",
        version: updateStatus.latest ?? currentVersion ?? "",
        restart_required: true,
        can_restart: updateStatus.can_restart,
        warnings: [],
        release_url: updateStatus.release_url,
        message: err instanceof Error ? err.message : "Could not restart Path of Assistant.",
      });
    }
  };

  const handleUpdate = async () => {
    if (updating || restarting) return;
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
          can_restart: result.can_restart,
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

          {cli && (
            <div className="space-y-3 rounded border border-[#3a1e20] bg-[#090607] p-4">
              {[cli.provider, cli.fallback].filter(Boolean).map((id) => (
                <CliModelPicker
                  key={id}
                  cli={id}
                  cliLabel={cli.options.find((o) => o.id === id)?.label ?? id}
                  selected={cli.models?.[id] ?? ""}
                  disabled={saving}
                  onSelect={(model) => void save(() => setCliModel(id, model))}
                />
              ))}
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
              {updateStatus.state === "restart_pending" && updateStatus.can_restart && (
                <button
                  type="button"
                  onClick={handleRestart}
                  disabled={restarting || updating}
                  className="inline-flex items-center gap-1 rounded border border-[#dfba78]/80 bg-[#6e4a1f] px-2 py-1 text-[11px] font-semibold text-[#f3e9dc] transition hover:bg-[#845a25] disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {restarting ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <RotateCw className="h-3 w-3" />
                  )}
                  {restarting ? "Restarting…" : "Restart"}
                </button>
              )}
              <button
                type="button"
                onClick={handleRecheck}
                disabled={updateStatus.state === "checking" || updating || restarting}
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
                href={SUPPORT_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md border border-[#b58a42]/80 bg-gradient-to-b from-[#24170c] to-[#150d07] px-3 py-1 text-xs font-semibold text-[#f2d291] transition hover:border-[#ebd094] hover:text-[#fff0c9]"
              >
                <Heart className="h-3.5 w-3.5 shrink-0 text-[#dfba78]" />
                Support
              </a>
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
