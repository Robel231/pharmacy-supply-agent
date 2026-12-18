/**
 * Formatting. Money arrives from the API as integer santim (1 ETB = 100 santim) and is
 * only turned into birr here, for display. Every "day" is an Addis Ababa day.
 */

export const TIME_ZONE = "Africa/Addis_Ababa";
const LOCALE = "en-GB";

const etb0 = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const etb2 = new Intl.NumberFormat("en-US", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const compact = new Intl.NumberFormat("en-US", {
  notation: "compact",
  maximumFractionDigits: 1,
});
const int = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });

/** `ETB 12,345` from santim. `cents: true` keeps the two decimals (invoices, unit prices). */
export function formatETB(santim: number, opts: { cents?: boolean; sign?: boolean } = {}): string {
  const birr = santim / 100;
  const body = (opts.cents ? etb2 : etb0).format(Math.abs(birr));
  const sign = birr < 0 ? "−" : opts.sign && birr > 0 ? "+" : "";
  return `${sign}ETB ${body}`;
}

/** `ETB 111K` from santim, for axes and tight tiles. */
export function formatETBCompact(santim: number): string {
  const birr = santim / 100;
  return `${birr < 0 ? "−" : ""}ETB ${compact.format(Math.abs(birr))}`;
}

/** Axis ticks: `0`, `20K`, `1.2M` in birr from santim. */
export function formatBirrTick(santim: number): string {
  const birr = santim / 100;
  return Math.abs(birr) < 10_000 ? int.format(birr) : compact.format(birr);
}

export function formatNumber(n: number): string {
  return int.format(n);
}

export function formatCompact(n: number): string {
  return compact.format(n);
}

/** `0.94` → `94%`; `digits` for `94.2%`. */
export function formatPercent(ratio: number, digits = 0): string {
  return `${(ratio * 100).toFixed(digits)}%`;
}

function toDate(value: string | number | Date): Date {
  return value instanceof Date ? value : new Date(value);
}

/** `18 Dec 2026` (Addis day). */
export function formatDate(value: string | number | Date): string {
  return toDate(value).toLocaleDateString(LOCALE, {
    timeZone: TIME_ZONE,
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

/** `18 Dec` (Addis day), for axes. */
export function formatDayShort(value: string | number | Date): string {
  return toDate(value).toLocaleDateString(LOCALE, {
    timeZone: TIME_ZONE,
    day: "numeric",
    month: "short",
  });
}

/** `18 Dec, 09:42` (Addis time). */
export function formatDateTime(value: string | number | Date): string {
  return toDate(value).toLocaleString(LOCALE, {
    timeZone: TIME_ZONE,
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["day", 86_400_000],
  ["hour", 3_600_000],
  ["minute", 60_000],
];

/** `3 hours ago`, `in 2 days`. */
export function formatRelative(value: string | number | Date, now: number = Date.now()): string {
  const diff = toDate(value).getTime() - now;
  for (const [unit, ms] of UNITS) {
    if (Math.abs(diff) >= ms) return rtf.format(Math.round(diff / ms), unit);
  }
  return "just now";
}

/** Whole days from now until `value` (negative when past), on Addis calendar days. */
export function daysUntil(value: string | number | Date, now: number = Date.now()): number {
  const day = (d: Date) =>
    Date.parse(d.toLocaleDateString("en-CA", { timeZone: TIME_ZONE }) + "T00:00:00Z");
  return Math.round((day(toDate(value)) - day(new Date(now))) / 86_400_000);
}

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts.length > 1 ? (parts.at(-1)?.[0] ?? "") : "")).toUpperCase() || "?";
}

export function titleCase(snake: string): string {
  const s = snake.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}
