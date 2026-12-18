import { ArrowDownRight, ArrowUpRight, Minus } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export type ScoreFormat = "percent" | "days" | "hours" | "ratio";

export interface ScoreMetric {
  key: string;
  label: string;
  /** null when the supplier has no history for it yet. */
  value: number | null;
  format: ScoreFormat;
  /** The median across suppliers, drawn as a tick. */
  benchmark?: number | null;
  /** Right end of the bar's scale. */
  scaleMax: number;
  betterWhen: "higher" | "lower";
  /** Extra line, e.g. "± 2.1 d spread" or "from 14 deliveries". */
  detail?: string;
}

export function formatScore(v: number, f: ScoreFormat): string {
  switch (f) {
    case "percent":
      return `${(v * 100).toFixed(0)}%`;
    case "days":
      return `${v.toFixed(1)} d`;
    case "hours":
      return `${v.toFixed(v < 10 ? 1 : 0)} h`;
    case "ratio": {
      const pct = (v - 1) * 100;
      return pct === 0 ? "at median" : `${pct > 0 ? "+" : "−"}${Math.abs(pct).toFixed(1)}%`;
    }
  }
}

function verdict(m: ScoreMetric): { text: string; good: boolean | null } {
  if (m.value == null || m.benchmark == null) return { text: "", good: null };
  const diff = m.value - m.benchmark;
  const tolerance = Math.abs(m.benchmark) * 0.02;
  if (Math.abs(diff) <= tolerance) return { text: "At median", good: null };
  const better = m.betterWhen === "higher" ? diff > 0 : diff < 0;
  return { text: better ? "Better than median" : "Worse than median", good: better };
}

/**
 * One supplier's record from history: a bullet bar per metric with the median across
 * suppliers as a tick, and a worded verdict (never colour alone).
 */
export function SupplierScorecard({
  name,
  subtitle,
  badge,
  metrics,
  footer,
  className,
}: {
  name: string;
  subtitle?: ReactNode;
  badge?: ReactNode;
  metrics: ScoreMetric[];
  footer?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex min-w-0 flex-col gap-4 rounded-xl border bg-card p-4 shadow-xs", className)}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="truncate text-sm font-semibold">{name}</h3>
          {subtitle && <p className="text-xs text-muted-foreground">{subtitle}</p>}
        </div>
        {badge}
      </div>
      <ul className="space-y-3.5">
        {metrics.map((m) => {
          const v = verdict(m);
          const pct = (x: number) => `${Math.min(100, Math.max(0, (x / (m.scaleMax || 1)) * 100))}%`;
          const VIcon = v.good === null ? Minus : v.good ? ArrowUpRight : ArrowDownRight;
          const valueText = m.value == null ? "No history" : formatScore(m.value, m.format);
          return (
            <li key={m.key} className="space-y-1.5">
              <div className="flex items-baseline justify-between gap-2 text-xs">
                <span className="text-muted-foreground">{m.label}</span>
                <span className={cn("font-semibold tnum", m.value == null && "font-normal text-muted-foreground")}>
                  {valueText}
                </span>
              </div>
              <div
                className="relative h-1.5 rounded-full bg-muted"
                role="meter"
                aria-label={m.label}
                aria-valuemin={0}
                aria-valuemax={m.scaleMax}
                aria-valuenow={m.value ?? undefined}
                aria-valuetext={`${valueText}${m.benchmark != null ? `, median ${formatScore(m.benchmark, m.format)}` : ""}`}
                title={m.benchmark != null ? `Median across suppliers: ${formatScore(m.benchmark, m.format)}` : undefined}
              >
                {m.value != null && (
                  <div className="absolute inset-y-0 left-0 rounded-full bg-[var(--series-1)]" style={{ width: pct(m.value) }} />
                )}
                {m.benchmark != null && (
                  <span
                    aria-hidden
                    className="absolute -top-1 h-3.5 w-0.5 -translate-x-1/2 rounded-full bg-foreground/70 ring-2 ring-card"
                    style={{ left: pct(m.benchmark) }}
                  />
                )}
              </div>
              {(v.text || m.detail) && (
                <div className="flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
                  {v.text ? (
                    <span
                      className={cn(
                        "inline-flex items-center gap-0.5",
                        v.good === true && "text-success-ink",
                        v.good === false && "text-critical-ink",
                      )}
                    >
                      <VIcon aria-hidden className="size-3" />
                      {v.text}
                    </span>
                  ) : (
                    <span />
                  )}
                  {m.detail && <span className="truncate">{m.detail}</span>}
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {footer && <div className="border-t pt-3 text-xs text-muted-foreground">{footer}</div>}
    </div>
  );
}
