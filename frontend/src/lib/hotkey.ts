/** A drawer hotkey as the native overlay registers it. */
export interface DrawerHotkey {
  vk: number;
  mods: number;
  label: string;
}

// Win32 RegisterHotKey modifier flags
const MOD_ALT = 0x1;
const MOD_CONTROL = 0x2;
const MOD_SHIFT = 0x4;
const MODIFIER_KEYS = new Set(["Control", "Alt", "Shift", "Meta", "AltGraph", "CapsLock"]);

// Turn a keydown into a Win32 hotkey. In WebView2 on Windows, keyCode is the Windows virtual-key code.
export function hotkeyFromEvent(e: KeyboardEvent): DrawerHotkey | null {
  if (MODIFIER_KEYS.has(e.key)) return null;
  const vk = e.keyCode;
  if (!vk) return null;
  const mods = (e.ctrlKey ? MOD_CONTROL : 0) | (e.altKey ? MOD_ALT : 0) | (e.shiftKey ? MOD_SHIFT : 0);
  let name = e.key;
  if (name === " ") name = "Space";
  else if (name.length === 1) name = name.toUpperCase();
  // Shift changes the printed character (Shift+1 = "!"); show the unshifted key instead.
  if (e.shiftKey && /^Digit\d$/.test(e.code)) name = e.code.slice(5);
  const parts = [e.ctrlKey && "Ctrl", e.altKey && "Alt", e.shiftKey && "Shift", name].filter(Boolean);
  return { vk, mods, label: parts.join("+") };
}
