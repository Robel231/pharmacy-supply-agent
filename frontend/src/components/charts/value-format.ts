import { formatBirrTick, formatETB, formatNumber, formatPercent } from "@/lib/format";

/** How a chart's numbers are written. `etb` values are santim. */
export type ValueFormat = "etb" | "number" | "percent" | "days";

export function formatValue(v: number, f: ValueFormat): string {
  switch (f) {
    case "etb":
      return formatETB(v);
    case "percent":
      return formatPercent(v, 1);
    case "days":
      return `${v.toFixed(1)} d`;
    default:
      return formatNumber(v);
  }
}

export function formatTick(v: number, f: ValueFormat): string {
  switch (f) {
    case "etb":
      return formatBirrTick(v);
    case "percent":
      return formatPercent(v);
    default:
      return Math.abs(v) >= 10_000 ? new Intl.NumberFormat("en-US", { notation: "compact" }).format(v) : formatNumber(v);
  }
}

/** Categorical slots in their fixed order; a series keeps its slot whatever is filtered. */
export const SERIES = [
  "var(--series-1)",
  "var(--series-2)",
  "var(--series-3)",
  "var(--series-4)",
  "var(--series-5)",
  "var(--series-6)",
  "var(--series-7)",
  "var(--series-8)",
] as const;

export interface SeriesDef {
  key: string;
  label: string;
  /** Fixed slot 0–7 so colour follows the entity, never its rank. */
  slot: number;
}
