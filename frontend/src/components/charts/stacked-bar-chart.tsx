"use client";

import { Bar, BarChart, CartesianGrid, Tooltip, XAxis, YAxis } from "recharts";
import { ChartCard, ChartFrame } from "./chart-card";
import { AXIS_PROPS, GRID_PROPS, type ChartTooltipProps, TooltipBox } from "./chart-tooltip";
import { formatTick, formatValue, SERIES, type SeriesDef, type ValueFormat } from "./value-format";

export type StackedDatum = { category: string } & Record<string, number | string>;

export interface StackedBarChartProps {
  data: StackedDatum[];
  series: SeriesDef[];
  format?: ValueFormat;
  /** Bars grow up (columns) or right (rows, better for long branch/product names). */
  orientation?: "columns" | "rows";
  title?: string;
  subtitle?: string;
  height?: number;
  bare?: boolean;
}

/**
 * Parts of a whole per category, e.g. stock value by risk class per branch, or spend
 * by supplier per week. Segments are separated by a 2px surface gap; the outer end is
 * rounded, the baseline square.
 */
export function StackedBarChart({
  data,
  series,
  format = "number",
  orientation = "columns",
  title,
  subtitle,
  height,
  bare,
}: StackedBarChartProps) {
  const rows = orientation === "rows";
  const h = height ?? (rows ? Math.max(140, data.length * 40 + 40) : 260);
  const last = series[series.length - 1]?.key;
  const total = (d: StackedDatum) => series.reduce((s, x) => s + (Number(d[x.key]) || 0), 0);

  return (
    <ChartCard
      bare={bare}
      title={title}
      subtitle={subtitle}
      legend={series.map((s) => ({ label: s.label, color: SERIES[s.slot % SERIES.length], shape: "swatch" }))}
      table={{
        columns: [{ label: "" }, ...series.map((s) => ({ label: s.label, align: "right" as const })), { label: "Total", align: "right" }],
        rows: data.map((d) => [d.category, ...series.map((s) => formatValue(Number(d[s.key]) || 0, format)), formatValue(total(d), format)]),
      }}
    >
      <ChartFrame height={h} label={`Stacked bar chart${title ? ` of ${title}` : ""}`}>
        {(width) => (
          <BarChart
            width={width}
            height={h}
            data={data}
            layout={rows ? "vertical" : "horizontal"}
            margin={{ top: 8, right: 12, bottom: 4, left: 0 }}
            barCategoryGap="28%"
          >
            <CartesianGrid {...GRID_PROPS} vertical={rows} horizontal={!rows} />
            {rows ? (
              <>
                <XAxis {...AXIS_PROPS} type="number" tickFormatter={(v: number) => formatTick(v, format)} />
                <YAxis {...AXIS_PROPS} type="category" dataKey="category" width={96} tick={{ fill: "var(--chart-ink)", fontSize: 12 }} />
              </>
            ) : (
              <>
                <XAxis {...AXIS_PROPS} dataKey="category" axisLine={{ stroke: "var(--chart-axis)" }} />
                <YAxis {...AXIS_PROPS} tickFormatter={(v: number) => formatTick(v, format)} width={44} />
              </>
            )}
            <Tooltip
              cursor={{ fill: "var(--muted)", fillOpacity: 0.6 }}
              content={(p: ChartTooltipProps) => {
                const d = p.payload?.[0]?.payload as StackedDatum | undefined;
                if (!p.active || !d) return null;
                return (
                  <TooltipBox
                    title={d.category}
                    rows={[...series].reverse().map((s) => ({
                      key: s.key,
                      label: s.label,
                      value: formatValue(Number(d[s.key]) || 0, format),
                      color: SERIES[s.slot % SERIES.length],
                      shape: "swatch",
                    }))}
                    footer={`Total ${formatValue(total(d), format)}`}
                  />
                );
              }}
            />
            {series.map((s) => (
              <Bar
                key={s.key}
                dataKey={s.key}
                name={s.label}
                stackId="a"
                fill={SERIES[s.slot % SERIES.length]}
                stroke="var(--chart-surface)"
                strokeWidth={2}
                maxBarSize={24}
                radius={s.key === last ? (rows ? [0, 4, 4, 0] : [4, 4, 0, 0]) : 0}
                isAnimationActive={false}
              />
            ))}
          </BarChart>
        )}
      </ChartFrame>
    </ChartCard>
  );
}
