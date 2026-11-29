// Categorical palette (dataviz skill reference palette). Validated with
// validate_palette.js: light on #ffffff and dark on #111113 — all hard
// checks pass. Light mode has a contrast WARN for slots 2–5, so charts
// ship a legend and a table view.
export const SERIES_LIGHT = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647'];
export const SERIES_DARK = ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263'];
export const OTHER_LIGHT = '#a1a1aa';
export const OTHER_DARK = '#52525b';

export function seriesColors(dark: boolean): string[] {
  return dark ? SERIES_DARK : SERIES_LIGHT;
}

// Colour follows the entity, not its rank: every account (and every asset) keeps
// its slot across sessions. Accounts and assets are separate namespaces, so an
// asset never takes an account's colour slot away.
type Namespace = 'accounts' | 'assets';
const KEYS: Record<Namespace, string> = { accounts: 'invest.colorSlots', assets: 'invest.colorSlots.assets' };

function load(ns: Namespace): Record<string, number> {
  try {
    const raw = localStorage.getItem(KEYS[ns]);
    return raw ? (JSON.parse(raw) as Record<string, number>) : {};
  } catch {
    return {};
  }
}

const slotsByNs: Record<Namespace, Record<string, number>> = { accounts: load('accounts'), assets: load('assets') };

/**
 * Returns slot index (0..7) for each id, or -1 when all 8 slots are taken.
 * Accounts: slots of deleted accounts are freed at once. Assets: a slot is freed only
 * when a new asset needs one, so an asset keeps its colour when it is absent on
 * some date (for example, sold and bought again).
 */
export function assignSlots(ids: string[], ns: Namespace = 'accounts'): Record<string, number> {
  const slots = slotsByNs[ns];
  let changed = false;
  const live = new Set(ids);
  const freeDead = () => {
    for (const id of Object.keys(slots)) {
      if (!live.has(id)) {
        delete slots[id];
        changed = true;
      }
    }
  };
  if (ns === 'accounts') freeDead();
  let used = new Set(Object.values(slots));
  for (const id of ids) {
    if (slots[id] !== undefined) continue;
    if (used.size >= 8 && ns === 'assets') {
      freeDead();
      used = new Set(Object.values(slots));
    }
    let free = -1;
    for (let i = 0; i < 8; i++) if (!used.has(i)) { free = i; break; }
    if (free === -1) continue;
    slots[id] = free;
    used.add(free);
    changed = true;
  }
  if (changed) {
    try {
      localStorage.setItem(KEYS[ns], JSON.stringify(slots));
    } catch {
      /* ignore */
    }
  }
  const out: Record<string, number> = {};
  for (const id of ids) out[id] = slots[id] ?? -1;
  return out;
}

/** Colour of a slot, or the neutral "other" colour when there is no slot. */
export function slotColor(slot: number | undefined, dark: boolean): string {
  if (slot === undefined || slot < 0) return dark ? OTHER_DARK : OTHER_LIGHT;
  return seriesColors(dark)[slot];
}
