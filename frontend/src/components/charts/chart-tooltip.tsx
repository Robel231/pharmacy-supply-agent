import type { ReactNode } from "react";
import type { TooltipContentProps } from "recharts";

export interface TooltipRow {
  key: string;
  label: string;
  value: string;
  color?: string;
  shape?: "line" | "dashed" | "swatch";
}

/** The hover readout: title, then one row per series with the value leading. */
export function TooltipBox({ title, rows, footer }: { title?: ReactNode; rows: TooltipRow[]; footer?: ReactNode }) {
  return (
    <div className="min-w-40 rounded-lg border bg-popover px-3 py-2 text-xs text-popover-foreground shadow-md">
      {title && <p className="mb-1.5 font-medium">{title}</p>}
      <ul className="space-y-1">
        {rows.map((r) => (
          <li key={r.key} className="flex items-center gap-2">
            {r.color && (
              <svg width="12" height="6" aria-hidden className="shrink-0">
                {r.shape === "swatch" ? (
                  <rect x="2" y="0" width="8" height="6" rx="1.5" fill={r.color} />
                ) : (
                  <line
                    x1="0"
                    y1="3"
                    x2="12"
                    y2="3"
                    stroke={r.color}
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeDasharray={r.shape === "dashed" ? "3 2" : undefined}
                  />
                )}
              </svg>
            )}
            <span className="font-semibold tnum">{r.value}</span>
            <span className="ml-auto pl-3 text-muted-foreground">{r.label}</span>
          </li>
        ))}
      </ul>
      {footer && <div className="mt-1.5 border-t pt-1.5 text-muted-foreground">{footer}</div>}
    </div>
  );
}

/** Recharts passes loosely typed props; this narrows them for our tooltips. */
export type ChartTooltipProps = TooltipContentProps;

/** Common axis/grid styling, so every chart shares one recessive chrome. */
export const AXIS_PROPS = {
  stroke: "var(--chart-axis)",
  tick: { fill: "var(--chart-ink-2)", fontSize: 11 },
  tickLine: false,
  axisLine: false,
} as const;

export const GRID_PROPS = {
  stroke: "var(--chart-grid)",
  strokeDasharray: undefined,
  vertical: false,
} as const;
