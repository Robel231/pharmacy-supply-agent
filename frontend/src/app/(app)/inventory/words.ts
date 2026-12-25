import { formatNumber, formatPercent, formatUnits } from "@/lib/format";

/** Days of cover in words; null means nothing is expected to sell. */
export function formatCover(days: number | null): string {
  if (days === null) return "No demand";
  if (days >= 365) return "Over a year";
  if (days === 0) return "0 days";
  return days < 10 ? `${formatUnits(days)} days` : `${formatNumber(days)} days`;
}

/** A probability that never claims certainty it does not have: `<1%`, `>99%`. */
export function formatRisk(p: number): string {
  if (p === 0 || p === 1) return formatPercent(p);
  if (p < 0.01) return "<1%";
  if (p > 0.99) return ">99%";
  return formatPercent(p);
}
