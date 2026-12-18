"use client";

import { CartesianGrid, Line, LineChart, Tooltip, XAxis, YAxis } from "recharts";
import { formatDayShort } from "@/lib/format";
import { ChartCard, ChartFrame } from "./chart-card";
import { AXIS_PROPS, GRID_PROPS, type ChartTooltipProps, TooltipBox } from "./chart-tooltip";
import { formatTick, formatValue, SERIES, type SeriesDef, type ValueFormat } from "./value-format";

export type TrendDatum = { date: string } & Record<string, number | string | null>;

export interface TrendChartProps {
  data: TrendDatum[];
  series: SeriesDef[];
  format?: ValueFormat;
  title?: string;
  subtitle?: string;
  height?: number;
  bare?: boolean;
  /** Dashed series keys (e.g. a baseline or a median). */
  dashed?: string[];
}

/**
 * Lines over days on one shared axis, e.g. agent vs baseline stock value in the
 * backtest, or a supplier's quoted price against the market median.
 */
export function TrendChart({ data, series, format = "number", title, subtitle, height = 240, bare, dashed = [] }: TrendChartProps) {
  const color = (s: SeriesDef) => SERIES[s.slot % SERIES.length];
  return (
    <ChartCard
      bare={bare}
      title={title}
      subtitle={subtitle}
      legend={series.map((s) => ({ label: s.label, color: color(s), shape: dashed.includes(s.key) ? "dashed" : "line" }))}
      table={{
        columns: [{ label: "Day" }, ...series.map((s) => ({ label: s.label, align: "right" as const }))],
        rows: data.map((d) => [d.date, ...series.map((s) => (d[s.key] == null ? "" : formatValue(Number(d[s.key]), format)))]),
      }}
    >
      <ChartFrame height={height} label={`Line chart${title ? ` of ${title}` : ""}`}>
        {(width) => (
          <LineChart width={width} height={height} data={data} margin={{ top: 8, right: 12, bottom: 4, left: 0 }}>
            <CartesianGrid {...GRID_PROPS} />
            <XAxis
              {...AXIS_PROPS}
              dataKey="date"
              tickFormatter={(d: string) => formatDayShort(`${d}T12:00:00Z`)}
              minTickGap={28}
              axisLine={{ stroke: "var(--chart-axis)" }}
            />
            <YAxis {...AXIS_PROPS} tickFormatter={(v: number) => formatTick(v, format)} width={44} />
            <Tooltip
              cursor={{ stroke: "var(--chart-axis)", strokeWidth: 1 }}
              content={(p: ChartTooltipProps) => {
                const d = p.payload?.[0]?.payload as TrendDatum | undefined;
                if (!p.active || !d) return null;
                return (
                  <TooltipBox
                    title={formatDayShort(`${d.date}T12:00:00Z`)}
                    rows={series
                      .filter((s) => d[s.key] != null)
                      .map((s) => ({
                        key: s.key,
                        label: s.label,
                        value: formatValue(Number(d[s.key]), format),
                        color: color(s),
                        shape: dashed.includes(s.key) ? "dashed" : "line",
                      }))}
                  />
                );
              }}
            />
            {series.map((s) => (
              <Line
                key={s.key}
                dataKey={s.key}
                name={s.label}
                stroke={color(s)}
                strokeWidth={2}
                strokeDasharray={dashed.includes(s.key) ? "5 4" : undefined}
                dot={false}
                activeDot={{ r: 4, stroke: "var(--chart-surface)", strokeWidth: 2 }}
                isAnimationActive={false}
                connectNulls
              />
            ))}
          </LineChart>
        )}
      </ChartFrame>
    </ChartCard>
  );
}
