"use client";

import { ChartLine, Table2 } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";

/** Measures its own width so charts render at the real size (no 0×0 first pass). */
export function ChartFrame({
  height,
  children,
  className,
  label,
}: {
  height: number;
  children: (width: number) => ReactNode;
  className?: string;
  /** Accessible name for the plot area. */
  label: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return (
    <div ref={ref} role="img" aria-label={label} className={cn("w-full min-w-0", className)} style={{ height }}>
      {width > 0 && children(width)}
    </div>
  );
}

export interface LegendItem {
  label: string;
  color: string;
  /** Mirrors the mark: a swatch for bars and areas, a line for lines. */
  shape?: "swatch" | "line" | "dashed" | "band";
}

export function ChartLegend({ items, className }: { items: LegendItem[]; className?: string }) {
  if (items.length < 2) return null;
  return (
    <ul className={cn("flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground", className)}>
      {items.map((i) => (
        <li key={i.label} className="flex items-center gap-1.5">
          {i.shape === "line" || i.shape === "dashed" ? (
            <svg width="14" height="6" aria-hidden>
              <line
                x1="0"
                y1="3"
                x2="14"
                y2="3"
                stroke={i.color}
                strokeWidth="2"
                strokeLinecap="round"
                strokeDasharray={i.shape === "dashed" ? "3 3" : undefined}
              />
            </svg>
          ) : (
            <span
              aria-hidden
              className="inline-block size-2.5 rounded-[3px]"
              style={{ background: i.color, opacity: i.shape === "band" ? 0.35 : 1 }}
            />
          )}
          {i.label}
        </li>
      ))}
    </ul>
  );
}

export interface ChartTable {
  columns: { label: string; align?: "left" | "right" }[];
  rows: (string | number)[][];
}

/**
 * Chart chrome: title, subtitle, legend, and a chart/table toggle so every value is
 * reachable without hovering.
 */
export function ChartCard({
  title,
  subtitle,
  legend,
  table,
  actions,
  children,
  className,
  bare,
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  legend?: LegendItem[];
  table?: ChartTable;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  /** No card border (when already inside a Panel). */
  bare?: boolean;
}) {
  const [view, setView] = useState<"chart" | "table">("chart");
  return (
    <div className={cn("flex min-w-0 flex-col gap-3", !bare && "rounded-xl border bg-card p-4 shadow-xs", className)}>
      {(title || table || actions) && (
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0 space-y-0.5">
            {title && <h3 className="text-sm font-semibold">{title}</h3>}
            {subtitle && <p className="text-xs text-muted-foreground">{subtitle}</p>}
          </div>
          <div className="flex shrink-0 items-center gap-1">
            {actions}
            {table && (
              <div className="flex rounded-md border p-0.5" role="group" aria-label="View">
                {(["chart", "table"] as const).map((v) => {
                  const Icon = v === "chart" ? ChartLine : Table2;
                  return (
                    <button
                      key={v}
                      type="button"
                      aria-pressed={view === v}
                      aria-label={v === "chart" ? "Chart view" : "Table view"}
                      onClick={() => setView(v)}
                      className={cn(
                        "flex size-6 items-center justify-center rounded text-muted-foreground",
                        view === v ? "bg-muted text-foreground" : "hover:text-foreground",
                      )}
                    >
                      <Icon className="size-3.5" />
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}
      {legend && view === "chart" && <ChartLegend items={legend} />}
      {view === "chart" || !table ? (
        children
      ) : (
        <div className="max-h-80 overflow-auto rounded-md border scrollbar-thin">
          <table className="w-full text-xs">
            <thead>
              <tr>
                {table.columns.map((c) => (
                  <th
                    key={c.label}
                    className={cn(
                      "sticky top-0 border-b bg-subtle px-2.5 py-1.5 font-medium text-muted-foreground",
                      c.align === "right" ? "text-right" : "text-left",
                    )}
                  >
                    {c.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.rows.map((r, i) => (
                <tr key={i} className="border-b last:border-0">
                  {r.map((cell, j) => (
                    <td
                      key={j}
                      className={cn(
                        "border-b px-2.5 py-1.5",
                        table.columns[j]?.align === "right" ? "text-right tnum" : "text-left",
                      )}
                    >
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
