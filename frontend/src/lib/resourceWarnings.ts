import type { PoBCalculatedStats } from "./api";

/** A mana pool that lasts longer than this while attacking is no problem in practice. */
const MANA_SECONDS = 20;

/** Mana and Spirit problems PoB2 sees in the build; empty when there are none. */
export function resourceWarnings(stats: PoBCalculatedStats): { text: string; detail: string }[] {
  const raw = (key: string) => Number(stats.raw?.[key]) || 0;
  const warnings = [];

  const spirit = stats.defence?.spirit_unreserved ?? 0;
  if (spirit < 0) {
    warnings.push({
      text: `Spirit ${Math.round(-spirit)} short`,
      detail:
        `The skills enabled in PoB2 reserve ${Math.round(-spirit)} more Spirit than you have there.\n` +
        "If they all work in the game, PoB2 is missing a quest reward: tick the quests that gave you Spirit in its " +
        "Config tab under Quest Rewards, save, and press Refresh PoB2.",
    });
  }

  const cost = raw("ManaPerSecondCost");
  const gain = raw("ManaRegenRecovery") + raw("ManaLeechGainRate");
  const pool = stats.defence?.mana_unreserved ?? 0;
  if (cost > gain && pool > 0) {
    const seconds = pool / (cost - gain);
    if (seconds < MANA_SECONDS) {
      warnings.push({
        text: `Mana lasts ${Math.max(1, Math.round(seconds))} s`,
        detail:
          `Using your main skill without a break costs ${cost.toFixed(0)} mana per second and you recover ${gain.toFixed(0)}.\n` +
          "Flasks and mana gained on kill or hit are not counted.",
      });
    }
  }
  return warnings;
}
