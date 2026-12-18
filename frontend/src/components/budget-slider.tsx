"use client";

import { useId } from "react";
import { Slider } from "@/components/ui/slider";
import { formatETB, formatETBCompact } from "@/lib/format";
import { cn } from "@/lib/utils";

export interface BudgetSliderProps {
  /** Current budget, santim. */
  value: number;
  /** Live updates while dragging (the label follows the thumb). */
  onChange: (santim: number) => void;
  /** Fires once on release: re-solve the plan here, not in onChange. */
  onCommit?: (santim: number) => void;
  min?: number;
  max: number;
  /** Step in santim; defaults to ETB 5,000. */
  step?: number;
  /** What the unconstrained plan would spend, santim: drawn as a marker. */
  needed?: number | null;
  /** The saved weekly budget, santim: drawn as a marker. */
  saved?: number | null;
  /** Label of the `saved` marker. */
  savedLabel?: string;
  label?: string;
  disabled?: boolean;
  /** Shows "re-solving…" next to the value. */
  solving?: boolean;
  className?: string;
}

function first(v: number | readonly number[]): number {
  return typeof v === "number" ? v : (v[0] ?? 0);
}

/**
 * The weekly cash budget. Dragging is cheap (label only); releasing commits, which is
 * when a page re-solves the plan. Markers show the saved budget and what the plan
 * would need with no budget limit, so the gap is visible.
 */
export function BudgetSlider({
  value,
  onChange,
  onCommit,
  min = 0,
  max,
  step = 500_000,
  needed,
  saved,
  savedLabel = "Saved",
  label = "Weekly budget",
  disabled,
  solving,
  className,
}: BudgetSliderProps) {
  const id = useId();
  const pct = (v: number) => `${Math.min(100, Math.max(0, ((v - min) / (max - min || 1)) * 100))}%`;
  const gap = needed != null ? needed - value : null;

  return (
    <div className={cn("space-y-3", className)}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <label htmlFor={id} className="text-xs font-medium text-muted-foreground">
          {label}
        </label>
        <div className="flex items-baseline gap-2">
          {solving && <span className="text-xs text-muted-foreground">re-solving…</span>}
          <output htmlFor={id} className="text-lg font-semibold tracking-tight tnum">
            {formatETB(value)}
          </output>
        </div>
      </div>
      <div className="relative pt-1 pb-5">
        <Slider
          id={id}
          value={[value]}
          min={min}
          max={max}
          step={step}
          disabled={disabled}
          onValueChange={(v) => onChange(first(v))}
          onValueCommitted={(v) => onCommit?.(first(v))}
          aria-label={label}
        />
        {[
          saved != null && { at: saved, text: savedLabel, key: "saved" },
          needed != null && needed <= max && { at: needed, text: "Plan needs", key: "needed" },
        ]
          .filter((m): m is { at: number; text: string; key: string } => Boolean(m))
          .map((m) => (
            <div
              key={m.key}
              className="pointer-events-none absolute top-0 flex -translate-x-1/2 flex-col items-center"
              style={{ left: pct(m.at) }}
            >
              <span aria-hidden className="h-3 w-px bg-foreground/40" />
              <span className="mt-2.5 text-[10px] whitespace-nowrap text-muted-foreground">
                {m.text} {formatETBCompact(m.at)}
              </span>
            </div>
          ))}
      </div>
      {gap != null && (
        <p className="text-xs text-muted-foreground">
          {gap > 0 ? (
            <>
              <span className="font-medium text-warning-ink">{formatETB(gap)}</span> short of what the plan needs
            </>
          ) : (
            <>Covers everything the plan needs</>
          )}
        </p>
      )}
    </div>
  );
}
