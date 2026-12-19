"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { MapPin, PanelRightOpen } from "lucide-react";
import {
  ClientLogState,
  OverlayPreferences,
  getOverlayState,
  launchInGameOverlay,
  sendOverlayCommand,
  updateOverlayConfig,
} from "@/lib/api";
import { hotkeyFromEvent } from "@/lib/hotkey";

const BUTTON =
  "rounded border border-[#4c2d23] bg-[#1a0e10] px-2.5 py-1 text-[11px] font-medium text-[#dfba78] transition hover:border-[#dfba78] disabled:opacity-50";

/** The overlay's "Build & HUD" settings: the Client.txt tracker and the overlay window itself. */
export default function OverlaySettingsPanel() {
  const [prefs, setPrefs] = useState<OverlayPreferences | null>(null);
  const [clientLog, setClientLog] = useState<ClientLogState | null>(null);
  const [running, setRunning] = useState(false);
  const [drawerKey, setDrawerKey] = useState('"');
  const [logPath, setLogPath] = useState("");
  const [capturing, setCapturing] = useState(false);
  const [notice, setNotice] = useState("");
  const opacityTimer = useRef<number | null>(null);

  const refresh = useCallback(async () => {
    const s = await getOverlayState();
    if (opacityTimer.current === null) setPrefs(s.preferences);
    setClientLog(s.client_log);
    setRunning(s.overlay_running);
    setDrawerKey(s.drawer_key);
    return s;
  }, []);

  useEffect(() => {
    refresh()
      .then((s) => setLogPath(s.client_log.log_path || ""))
      .catch(() => setNotice("Could not load the overlay settings."));
    // The overlay can be opened, closed or unlocked while this dialog is open
    const timer = window.setInterval(() => refresh().catch(() => {}), 3000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const save = useCallback(
    async (patch: Partial<OverlayPreferences> & { client_txt_path?: string }) => {
      setNotice("");
      try {
        const res = await updateOverlayConfig(patch);
        setPrefs(res.preferences);
        setClientLog(res.client_log);
        if (patch.client_txt_path !== undefined) {
          setNotice(
            res.client_log.found ? "Client.txt connected." : "Client.txt not found at that path."
          );
        }
      } catch (err) {
        setNotice(err instanceof Error ? err.message : "Could not save the setting.");
      }
    },
    []
  );

  const changeOpacity = (opacity: number) => {
    setPrefs((p) => (p ? { ...p, opacity } : p));
    if (opacityTimer.current !== null) window.clearTimeout(opacityTimer.current);
    opacityTimer.current = window.setTimeout(() => {
      opacityTimer.current = null;
      void save({ opacity });
    }, 180);
  };

  // The overlay process owns the key: it checks it, registers it and stores it
  const sendKey = useCallback(
    async (
      command: "set_drawer_key" | "reset_drawer_key",
      wanted: string,
      payload?: Record<string, unknown>
    ) => {
      try {
        await sendOverlayCommand(command, payload);
        for (let i = 0; i < 10; i++) {
          await new Promise((r) => window.setTimeout(r, 200));
          if ((await refresh()).drawer_key === wanted) {
            setNotice(`Drawer key set to ${wanted}.`);
            return;
          }
        }
        setNotice("The overlay did not accept that key. Pick another one.");
      } catch (err) {
        setNotice(err instanceof Error ? err.message : "Could not set that key.");
      }
    },
    [refresh]
  );

  useEffect(() => {
    if (!capturing) return;
    const onKey = (e: KeyboardEvent) => {
      e.preventDefault();
      e.stopImmediatePropagation();
      if (e.key === "Escape") {
        setCapturing(false);
        return;
      }
      const key = hotkeyFromEvent(e);
      if (!key) return;
      setCapturing(false);
      void sendKey("set_drawer_key", key.label, { ...key });
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [capturing, sendKey]);

  const toggleOverlay = async () => {
    try {
      if (running) await sendOverlayCommand("quit");
      else setNotice((await launchInGameOverlay()).message);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "The overlay did not respond.");
    }
  };

  const zoneText = clientLog?.zone
    ? clientLog.zone +
      (clientLog.area_level ? ` (area level ${clientLog.area_level})` : "") +
      (clientLog.character_level
        ? ` · ${clientLog.character_name}, level ${clientLog.character_level}`
        : "")
    : "Read-only: shows your current zone and level.";

  return (
    <>
      <div className="rounded border border-[#3a1e20] bg-[#090607] p-4 text-xs">
        <div className="flex items-center justify-between">
          <span className="flex items-center gap-1.5 text-sm font-semibold text-[#f3e9dc]">
            <MapPin className="h-4 w-4 text-[#dfba78]" />
            Game log (Client.txt)
          </span>
          <span className={clientLog?.found ? "text-emerald-300" : "text-[#9c8985]"}>
            {clientLog?.found ? "Connected" : "Not found"}
          </span>
        </div>
        <p className="mt-1 text-[#9c8985]">{zoneText}</p>
        <div className="mt-2 flex gap-1.5">
          <input
            value={logPath}
            onChange={(e) => setLogPath(e.target.value)}
            aria-label="Path of Client.txt"
            placeholder="C:\...\Path of Exile 2\logs\Client.txt"
            className="min-w-0 flex-1 rounded border border-[#321d1f] bg-[#080405] px-2 py-1 font-mono text-[10.5px] text-[#dcd1c7] placeholder:text-[#665651] focus:border-[#dfba78] focus:outline-none"
          />
          <button
            type="button"
            className={BUTTON}
            disabled={!logPath.trim()}
            onClick={() => save({ client_txt_path: logPath.trim() })}
          >
            Set
          </button>
        </div>
      </div>

      {prefs && (
        <div className="space-y-3 rounded border border-[#3a1e20] bg-[#090607] p-4 text-xs text-[#d6c9bf]">
          <div className="flex items-center justify-between gap-2">
            <span className="text-sm font-semibold text-[#f3e9dc]">In-game overlay</span>
            <button
              type="button"
              className={`${BUTTON} inline-flex items-center gap-1`}
              onClick={toggleOverlay}
            >
              <PanelRightOpen className="h-3 w-3" />
              {running ? "Quit overlay" : "Open overlay"}
            </button>
          </div>
          <label className="flex cursor-pointer items-center justify-between gap-2">
            Hide outside Path of Exile 2
            <input
              type="checkbox"
              checked={prefs.auto_hide_outside_poe2}
              onChange={(e) => save({ auto_hide_outside_poe2: e.target.checked })}
              className="accent-[#dfba78]"
            />
          </label>
          <label
            className={`flex items-center justify-between gap-2 ${
              running ? "cursor-pointer" : "opacity-50"
            }`}
          >
            Lock mini HUD (clicks go through to the game)
            <input
              type="checkbox"
              disabled={!running}
              checked={running && prefs.click_through}
              onChange={(e) => save({ click_through: e.target.checked })}
              className="accent-[#dfba78]"
            />
          </label>
          <label className="block">
            <span className="mb-1 flex justify-between">
              Opacity
              <span className="font-mono text-[#dfba78]">{Math.round(prefs.opacity * 100)}%</span>
            </span>
            <input
              type="range"
              min={0.4}
              max={1}
              step={0.02}
              value={prefs.opacity}
              onChange={(e) => changeOpacity(parseFloat(e.target.value))}
              className="w-full cursor-pointer accent-[#dfba78]"
            />
          </label>
          <div className="flex items-center justify-between gap-2">
            <span>Drawer key</span>
            <span className="flex gap-1.5">
              <button
                type="button"
                className={`${BUTTON} font-mono`}
                disabled={!running}
                title="Click, then press the key you want. Esc cancels."
                onClick={() => setCapturing((v) => !v)}
              >
                {capturing ? "Press a key…" : drawerKey}
              </button>
              {drawerKey !== '"' && (
                <button
                  type="button"
                  className={BUTTON}
                  disabled={!running}
                  onClick={() => sendKey("reset_drawer_key", '"')}
                >
                  Reset
                </button>
              )}
            </span>
          </div>
          {!running && (
            <p className="text-[11px] text-[#8a7672]">Open the overlay to change its key or lock it.</p>
          )}
        </div>
      )}
      {notice && <p className="text-xs text-[#e9cf94]">{notice}</p>}
    </>
  );
}
