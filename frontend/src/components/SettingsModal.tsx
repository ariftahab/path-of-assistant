"use client";

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  ExternalLink,
  Github,
  Globe,
  Heart,
  Loader2,
  RefreshCw,
  RotateCw,
  Settings,
  X,
} from "lucide-react";
import ApiKeyForm from "./ApiKeyForm";
import CliModelPicker from "./CliModelPicker";
import CliUsagePanel from "./CliUsagePanel";
import OverlaySettingsPanel from "./OverlaySettingsPanel";
import {
  AppSettings,
  GITHUB_REPO_URL,
  SUPPORT_URL,
  UiLanguage,
  UpdateResult,
  UpdateStatus,
  checkForUpdates,
  getAppSettings,
  restartApp,
  runAppUpdate,
  setApiKey,
  setCliFallback,
  setCliModel,
  setCliProvider,
  setOllamaNumCtx,
  setOllamaVision,
  setOpenInAppWindow,
  setPriceCheckEnabled,
  waitForServerRestart,
} from "@/lib/settings";
import { UI_LANGUAGES, useI18n } from "@/lib/i18n";
import { errorText } from "@/lib/translate";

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
  /** Open at the AI usage panel instead of the top */
  showUsage?: boolean;
}

export default function SettingsModal({ isOpen, onClose, showUsage = false }: SettingsModalProps) {
  const { lang, setLang, t, ts } = useI18n();
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [updateStatus, setUpdateStatus] = useState<UpdateStatus>(IDLE_UPDATE);
  const [updating, setUpdating] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [updateResult, setUpdateResult] = useState<UpdateResult | null>(null);
  const [numCtxDraft, setNumCtxDraft] = useState<string>("");

  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    setError(null);
    getAppSettings()
      .then((s) => {
        if (!cancelled) {
          setSettings(s);
          if (s.openai_endpoint?.num_ctx) {
            setNumCtxDraft(String(s.openai_endpoint.num_ctx));
          }
        }
      })
      .catch((err) => {
        if (!cancelled) setError(errorText("err.load_settings", err));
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
  const cliLabel = (id: string) => cli?.options.find((o) => o.id === id)?.label ?? id;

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
      message: t("settings.restart_reload"),
    });
    try {
      const { target_version } = await restartApp();
      const ready = await waitForServerRestart(currentVersion, target_version);
      if (ready) {
        window.location.reload();
        return;
      }
      throw new Error(t("settings.restart_timeout"));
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
        message: errorText("err.restart", err),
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
        message: errorText("err.update", err),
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
      setError(errorText("err.save", err));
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

  const handleLanguageChange = async (next: UiLanguage) => {
    setSaving(true);
    setError(null);
    try {
      await setLang(next);
      setSettings((prev) => (prev ? { ...prev, ui_language: next } : prev));
    } catch (err) {
      setError(errorText("err.save", err));
    } finally {
      setSaving(false);
    }
  };

  const cliSelectClass =
    "w-[196px] shrink-0 rounded border border-[#4a2023] bg-[#160b0d] px-2.5 py-1.5 text-xs text-[#f3e9dc] transition hover:border-[#8f2929] focus:border-[#dfba78] focus:outline-none disabled:opacity-50";

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm">
      <div className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-lg border border-[#4f2428] bg-[#0d0809] shadow-[0_24px_64px_rgba(0,0,0,0.88)]">
        <div className="flex items-center justify-between border-b border-[#2a1618] px-5 py-4">
          <div className="flex items-center gap-2.5">
            <Settings className="h-5 w-5 text-[#dfba78]" />
            <h2 className="font-display text-base font-semibold text-[#f3e9dc]">
              {t("settings.title")}
            </h2>
          </div>
          <button
            onClick={onClose}
            className="rounded p-1.5 text-[#9c8985] transition hover:bg-[#1d1012] hover:text-[#f3e9dc]"
            aria-label={t("settings.close")}
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="space-y-4 p-5">
          {/* Interface Language */}
          <div className="rounded border border-[#3a1e20] bg-[#090607] p-4">
            <div className="flex items-center justify-between gap-4">
              <div>
                <label
                  htmlFor="ui-language"
                  className="inline-flex items-center gap-1.5 text-sm font-semibold text-[#f3e9dc]"
                >
                  <Globe className="h-4 w-4 text-[#dfba78]" />
                  {t("settings.language_title")}
                </label>
                <p className="mt-0.5 text-xs text-[#9c8985]">
                  {t("settings.language_desc")}
                </p>
              </div>
              <select
                id="ui-language"
                value={lang}
                disabled={saving}
                onChange={(e) => void handleLanguageChange(e.target.value as UiLanguage)}
                className={cliSelectClass}
              >
                {UI_LANGUAGES.map((opt) => (
                  <option key={opt.id} value={opt.id}>
                    {opt.id === "en" ? opt.nativeLabel : `${opt.nativeLabel} (${opt.englishLabel})`}
                  </option>
                ))}
              </select>
            </div>
          </div>
          {cli && (
            <div className="space-y-3 rounded border border-[#3a1e20] bg-[#090607] p-4">
              <div className="flex items-center justify-between gap-4">
                <div>
                  <label htmlFor="cli-provider" className="text-sm font-semibold text-[#f3e9dc]">
                    {t("settings.ai_cli_title")}
                  </label>
                  <p className="mt-0.5 text-xs text-[#9c8985]">
                    {t("settings.ai_cli_desc")}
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
                      {o.installed ? o.label : `${o.label} (${t("settings.not_installed")})`}
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex items-center justify-between gap-4">
                <div>
                  <label htmlFor="cli-fallback" className="text-sm font-semibold text-[#f3e9dc]">
                    {t("settings.ai_cli_fallback")}
                  </label>
                  <p className="mt-0.5 text-xs text-[#9c8985]">
                    {t("settings.ai_cli_fallback_desc")}
                  </p>
                </div>
                <select
                  id="cli-fallback"
                  value={cli.fallback}
                  disabled={saving}
                  onChange={(e) => void save(() => setCliFallback(e.target.value))}
                  className={cliSelectClass}
                >
                  <option value="">{t("settings.ai_cli_none")}</option>
                  {cli.options
                    .filter((o) => o.id !== cli.provider)
                    .map((o) => (
                      <option key={o.id} value={o.id} disabled={!o.installed}>
                        {o.installed ? o.label : `${o.label} (${t("settings.not_installed")})`}
                      </option>
                    ))}
                </select>
              </div>
              {(cli.provider === "claude" || cli.fallback === "claude") && !settings.api_keys?.claude?.key_end && (
                <p className="text-[11px] leading-relaxed text-[#e9cf94]">
                  {t("settings.claude_terms")}
                </p>
              )}
            </div>
          )}

          {cli && (
            <div className="space-y-3 rounded border border-[#3a1e20] bg-[#090607] p-4">
              {[cli.provider, cli.fallback].filter(Boolean).map((id) => {
                const apiKey = settings.api_keys?.[id];
                return (
                  <div key={id} className="space-y-3">
                    <CliModelPicker
                      // Another key can have other models
                      key={apiKey?.key_end}
                      cli={id}
                      cliLabel={cliLabel(id)}
                      selected={cli.models?.[id] ?? ""}
                      disabled={saving}
                      onSelect={(model) => void save(() => setCliModel(id, model))}
                    />
                    {apiKey && (
                      <ApiKeyForm
                        key={`${apiKey.key_end}|${apiKey.base_url}`}
                        cli={id}
                        cliLabel={cliLabel(id)}
                        saved={apiKey}
                        disabled={saving}
                        onSave={(key, baseUrl) => void save(() => setApiKey(id, key, baseUrl))}
                      />
                    )}
                    {id === "ollama" && settings.openai_endpoint && (
                      <div className="space-y-3 border-t border-[#2a1618] pt-3">
                        <p className="text-[11px] text-[#dfba78]">{t("ollama.small_model_note")}</p>
                        <div className="flex items-start justify-between gap-4">
                          <div>
                            <div className="text-xs font-semibold text-[#f3e9dc]">
                              {t("ollama.vision_title")}
                            </div>
                            <p className="mt-0.5 text-[11px] text-[#9c8985]">
                              {t("ollama.vision_desc")}
                            </p>
                          </div>
                          <button
                            type="button"
                            role="switch"
                            aria-checked={settings.openai_endpoint.vision_enabled}
                            aria-label={t("ollama.vision_title")}
                            disabled={saving}
                            onClick={() =>
                              void save(() => setOllamaVision(!settings.openai_endpoint!.vision_enabled))
                            }
                            className={`relative mt-0.5 h-6 w-11 shrink-0 rounded-full border transition disabled:cursor-not-allowed disabled:opacity-50 ${
                              settings.openai_endpoint.vision_enabled
                                ? "border-[#dfba78] bg-[#6e4a1f]"
                                : "border-[#4a2225] bg-[#190e10]"
                            }`}
                          >
                            <span
                              className={`absolute top-0.5 rounded-full bg-[#f3dca4] transition-all ${
                                settings.openai_endpoint.vision_enabled ? "left-[22px]" : "left-0.5"
                              }`}
                              style={{ height: 18, width: 18 }}
                            />
                          </button>
                        </div>

                        <div className="flex items-center justify-between gap-4">
                          <div>
                            <label
                              htmlFor="ollama-num-ctx"
                              className="text-xs font-semibold text-[#f3e9dc]"
                            >
                              {t("ollama.num_ctx_title")}
                            </label>
                            <p className="mt-0.5 text-[11px] text-[#9c8985]">
                              {t("ollama.num_ctx_desc")}
                            </p>
                          </div>
                          <div className="flex shrink-0 items-center gap-1.5">
                            <input
                              id="ollama-num-ctx"
                              type="number"
                              min={2048}
                              max={1048576}
                              step={1024}
                              value={numCtxDraft || String(settings.openai_endpoint.num_ctx)}
                              disabled={saving}
                              onChange={(e) => setNumCtxDraft(e.target.value)}
                              className="w-24 rounded border border-[#4a2023] bg-[#160b0d] px-2 py-1 text-right text-xs tabular-nums text-[#f3e9dc] focus:border-[#dfba78] focus:outline-none disabled:opacity-50"
                            />
                            <button
                              type="button"
                              disabled={
                                saving ||
                                !numCtxDraft ||
                                Number(numCtxDraft) === settings.openai_endpoint.num_ctx
                              }
                              onClick={() => {
                                const parsed = Math.round(Number(numCtxDraft));
                                if (Number.isFinite(parsed)) {
                                  void save(() => setOllamaNumCtx(parsed));
                                }
                              }}
                              className="rounded border border-[#dfba78] bg-[#6e4a1f] px-2.5 py-1 text-xs font-semibold text-[#f3e9dc] transition hover:bg-[#845a27] disabled:opacity-50"
                            >
                              {t("apikey.save")}
                            </button>
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {cli && (
            <CliUsagePanel
              clis={[cli.provider, cli.fallback].filter(Boolean).map((id) => ({ id, label: cliLabel(id) }))}
              labelOf={cliLabel}
              scrollIntoView={showUsage}
            />
          )}

          {!settings && !error && (
            <div className="flex items-center gap-2 text-xs text-[#9c8985]">
              <Loader2 className="h-4 w-4 animate-spin" />
              {t("settings.loading")}
            </div>
          )}

          {price && (
            <div className="rounded border border-[#3a1e20] bg-[#090607] p-4">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <div className="text-sm font-semibold text-[#f3e9dc]">{t("settings.price_title")}</div>
                  <p className="mt-0.5 text-xs text-[#9c8985]">
                    {t("settings.price_desc")}
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={price.enabled}
                  aria-label={t("settings.price_title")}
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
                  <span className="font-semibold">{t("settings.risk")} </span>
                  {ts(price.risk_note)}
                </div>
              </div>

              <p className="mt-2.5 text-[11px] text-[#8a7672]">
                {price.locked
                  ? t("settings.price_locked")
                  : price.enabled
                  ? t("settings.currently_on")
                  : t("settings.currently_off")}
              </p>
            </div>
          )}

          {settings && (
            <div className="rounded border border-[#3a1e20] bg-[#090607] p-4">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <div className="text-sm font-semibold text-[#f3e9dc]">
                    {t("settings.window_label")}
                  </div>
                  <p className="mt-0.5 text-xs text-[#9c8985]">
                    {t("settings.window_desc")}
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={settings.open_in_app_window}
                  aria-label={t("settings.window_label")}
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
                  {t("settings.checking")}
                </span>
              )}
              {updateStatus.state === "up_to_date" && (
                <span className="inline-flex items-center gap-1 text-emerald-400">
                  <CheckCircle2 className="h-3 w-3" />
                  {t("settings.up_to_date")}
                </span>
              )}
              {updateStatus.state === "update_available" && updateStatus.latest && (
                <a
                  href={updateStatus.release_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 rounded border border-[#7a5a1e]/70 bg-[#1c1508] px-1.5 py-0.5 text-[11px] font-medium text-[#e9cf94] transition hover:border-[#dfba78]"
                >
                  {t("settings.available", { version: updateStatus.latest })}
                  <ExternalLink className="h-2.5 w-2.5" />
                </a>
              )}
              {updateStatus.state === "restart_pending" && (
                <span className="text-[#e9cf94]">
                  {updateStatus.latest ? `v${updateStatus.latest} · ` : ""}
                  {t("settings.restart_to_finish")}
                </span>
              )}
              {updateStatus.state === "error" && updateStatus.message && (
                <span className="text-[#8a7672]">{ts(updateStatus.message)}</span>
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
                  {updating ? t("settings.updating") : t("settings.update")}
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
                  {restarting ? t("settings.restarting") : t("settings.restart")}
                </button>
              )}
              <button
                type="button"
                onClick={handleRecheck}
                disabled={updateStatus.state === "checking" || updating || restarting}
                title={t("settings.check_updates")}
                aria-label={t("settings.check_updates")}
                className="inline-flex items-center gap-1 text-xs text-[#9c8985] transition hover:text-[#dfba78] disabled:opacity-50"
              >
                <RefreshCw
                  className={`h-3 w-3 ${updateStatus.state === "checking" ? "animate-spin" : ""}`}
                />
                {t("settings.check")}
              </button>
              <a
                href={SUPPORT_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md border border-[#b58a42]/80 bg-gradient-to-b from-[#24170c] to-[#150d07] px-3 py-1 text-xs font-semibold text-[#f2d291] transition hover:border-[#ebd094] hover:text-[#fff0c9]"
              >
                <Heart className="h-3.5 w-3.5 shrink-0 text-[#dfba78]" />
                {t("common.support")}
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
              <div>{ts(updateResult.message)}</div>
              {updateResult.warnings.map((w) => (
                <div key={w} className="mt-1 text-[#e9cf94]">
                  {ts(w)}
                </div>
              ))}
              {(updateResult.status === "failed" || updateResult.warnings.length > 0) && (
                <a
                  href={updateResult.release_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="mt-1 inline-flex items-center gap-1 font-medium text-[#dfba78] underline underline-offset-2 hover:text-[#f3dca4]"
                >
                  {t("settings.release_page")}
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
