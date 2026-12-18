import { ArrowDownRight, ArrowUpRight, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { TONE_DOT } from "@/components/status-badge";
import { Skeleton } from "@/components/ui/skeleton";
import type { Tone } from "@/lib/status";
import { cn } from "@/lib/utils";

export interface KpiDelta {
  /** Display text, already formatted and signed: `+ETB 4,200`, `−3 days`. */
  label: string;
  direction: "up" | "down" | "flat";
  /** Whether this direction is good news; picks the colour. */
  good: boolean;
  /** What it is compared with: `vs baseline`, `vs last week`. */
  versus?: string;
}

export interface KpiCardProps {
  label: string;
  /** Formatted value. `null` means no data (shown as an em dash), never zero. */
  value: string | null;
  hint?: ReactNode;
  delta?: KpiDelta;
  icon?: LucideIcon;
  /** A status tone for the small marker beside the label (e.g. critical when stockouts > 0). */
  tone?: Tone;
  /** Up to ~14 points for a sparkline in the recessive ink. */
  trend?: number[];
  loading?: boolean;
  className?: string;
}

function Sparkline({ points }: { points: number[] }) {
  if (points.length < 2) return null;
  const w = 72;
  const h = 22;
  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = max - min || 1;
  const xy = points.map((p, i) => [(i / (points.length - 1)) * w, h - 2 - ((p - min) / span) * (h - 4)] as const);
  const d = xy.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const [lx, ly] = xy[xy.length - 1];
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden className="hidden shrink-0 overflow-visible sm:block">
      <path d={d} fill="none" stroke="var(--chart-ink-2)" strokeOpacity={0.55} strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={lx} cy={ly} r={2.5} fill="var(--series-1)" stroke="var(--card)" strokeWidth={1.5} />
    </svg>
  );
}

/** A stat tile: label, one value, an optional signed delta against a named comparison. */
export function KpiCard({ label, value, hint, delta, icon: Icon, tone, trend, loading, className }: KpiCardProps) {
  const deltaClass = !delta
    ? ""
    : delta.direction === "flat"
      ? "text-muted-foreground"
      : delta.good
        ? "text-success-ink"
        : "text-critical-ink";
  const DeltaIcon = delta?.direction === "down" ? ArrowDownRight : ArrowUpRight;
  return (
    <div className={cn("flex min-w-0 flex-col gap-2 rounded-xl border bg-card p-3.5 shadow-xs sm:p-4", className)}>
      <div className="flex items-center justify-between gap-2">
        <span className="flex min-w-0 items-center gap-1.5 text-xs font-medium text-muted-foreground">
          {tone && <span aria-hidden className={cn("size-1.5 shrink-0 rounded-full", TONE_DOT[tone])} />}
          <span className="truncate">{label}</span>
        </span>
        {Icon && <Icon aria-hidden className="size-4 shrink-0 text-muted-foreground/70" />}
      </div>
      <div className="flex items-end justify-between gap-3">
        {loading ? (
          <Skeleton className="h-7 w-24" />
        ) : (
          <span
            className={cn(
              "truncate text-xl leading-7 font-semibold tracking-tight sm:text-[22px]",
              value === null && "text-muted-foreground/60",
            )}
            title={value === null ? "No data yet" : undefined}
          >
            {value ?? "—"}
          </span>
        )}
        {trend && !loading && <Sparkline points={trend} />}
      </div>
      {(delta || hint) && (
        <div className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs">
          {delta && (
            <span className={cn("inline-flex items-center gap-0.5 font-medium", deltaClass)}>
              {delta.direction !== "flat" && <DeltaIcon aria-hidden className="size-3.5" />}
              {delta.label}
            </span>
          )}
          {delta?.versus && <span className="text-muted-foreground">{delta.versus}</span>}
          {hint && <span className="truncate text-muted-foreground">{hint}</span>}
        </div>
      )}
    </div>
  );
}

export function KpiGrid({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("grid grid-cols-2 gap-3 lg:grid-cols-4", className)}>{children}</div>;
}
