// Choices saved by the backend (backend/data/app_settings.json), so they survive restarts and
// are seen by the CLI tool and the MCP server too.

const API_BASE = process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ?? "";

export interface PriceCheckSetting {
  enabled: boolean;
  /** Where the current value comes from. "environment" cannot be changed from the app. */
  source: "environment" | "settings" | "env_file" | "default";
  locked: boolean;
  risk_note: string;
}

export interface CliSetting {
  provider: string;
  /** "" = no fallback */
  fallback: string;
  /** "" = chosen automatically */
  agy_model: string;
  options: { id: string; label: string; installed: boolean }[];
}

export interface AppSettings {
  cli: CliSetting;
  trade_price_check: PriceCheckSetting;
  open_in_app_window: boolean;
}

async function readError(res: Response, fallback: string): Promise<string> {
  try {
    const body = await res.json();
    return typeof body?.detail === "string" ? body.detail : fallback;
  } catch {
    return fallback;
  }
}

export async function getAppSettings(): Promise<AppSettings> {
  const res = await fetch(`${API_BASE}/api/settings`);
  if (!res.ok) throw new Error(await readError(res, "Could not load settings."));
  return res.json();
}

export const GITHUB_REPO_URL = "https://github.com/ariftahab/path-of-assistant";

export interface UpdateStatus {
  state: "idle" | "checking" | "up_to_date" | "update_available" | "restart_pending" | "error";
  current: string | null;
  latest: string | null;
  release_url: string;
  mode?: "git" | "zip";
  message: string | null;
}

export interface UpdateResult {
  status: "updated" | "up_to_date" | "failed" | "busy";
  method: "git" | "zip";
  previous_version: string;
  version: string;
  restart_required: boolean;
  warnings: string[];
  release_url: string;
  message: string;
}

export async function checkForUpdates(force = false): Promise<UpdateStatus> {
  try {
    const res = await fetch(`${API_BASE}/api/update/status${force ? "?force=true" : ""}`);
    if (!res.ok) throw new Error(await readError(res, "Could not check for updates."));
    return res.json();
  } catch (err) {
    return {
      state: "error",
      current: null,
      latest: null,
      release_url: `${GITHUB_REPO_URL}/releases`,
      message: err instanceof Error ? err.message : "Could not check for updates.",
    };
  }
}

export async function runAppUpdate(): Promise<UpdateResult> {
  const res = await fetch(`${API_BASE}/api/update`, { method: "POST" });
  if (!res.ok) throw new Error(await readError(res, "Update failed."));
  return res.json();
}

async function saveSettings(patch: Record<string, unknown>): Promise<AppSettings> {
  const res = await fetch(`${API_BASE}/api/settings`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  if (!res.ok) throw new Error(await readError(res, "Could not save the setting."));
  return res.json();
}

export const setPriceCheckEnabled = (enabled: boolean) =>
  saveSettings({ trade_price_check_enabled: enabled });

export const setOpenInAppWindow = (enabled: boolean) =>
  saveSettings({ open_in_app_window: enabled });

export const setCliProvider = (provider: string) => saveSettings({ cli_provider: provider });

export const setCliFallback = (provider: string) =>
  saveSettings({ cli_fallback_provider: provider });

export const setAgyModel = (model: string) => saveSettings({ agy_selected_model: model });
