"use client";

import { Area, CartesianGrid, ComposedChart, Line, ReferenceArea, ReferenceLine, Scatter, Tooltip, XAxis, YAxis } from "recharts";
import { formatDayShort, formatNumber } from "@/lib/format";
import { ChartCard, ChartFrame, type LegendItem } from "./chart-card";
import { AXIS_PROPS, GRID_PROPS, type ChartTooltipProps, TooltipBox, type TooltipRow } from "./chart-tooltip";

/** A past day: units sold, and whether the shelf was empty (sales understate demand). */
export interface SalesPoint {
  date: string; // YYYY-MM-DD, Addis day
  units: number;
  stockout?: boolean;
}

/** A future day: forecast mean and a range (e.g. the 10th–90th percentile). */
export interface ForecastPoint {
  date: string;
  mean: number;
  low: number;
  high: number;
}

export interface CalendarMarker {
  start: string;
  end?: string;
  label: string;
  kind: "holiday" | "fasting" | "season" | "local_event" | "weather";
}

interface Row {
  date: string;
  units?: number;
  stockoutUnits?: number;
  mean?: number;
  band?: [number, number];
}

const ACTUAL = "var(--series-1)";
const FORECAST = "var(--series-1)";
const STOCKOUT = "var(--tone-critical)";

function mergeRows(history: SalesPoint[], forecast: ForecastPoint[]): Row[] {
  const byDate = new Map<string, Row>();
  for (const h of history) {
    byDate.set(h.date, { date: h.date, units: h.units, stockoutUnits: h.stockout ? h.units : undefined });
  }
  for (const f of forecast) {
    const row = byDate.get(f.date) ?? { date: f.date };
    row.mean = f.mean;
    row.band = [f.low, f.high];
    byDate.set(f.date, row);
  }
  // join the lines: the last actual day also starts the forecast line
  const last = history[history.length - 1];
  if (last && forecast.length && !byDate.get(last.date)?.mean) {
    const r = byDate.get(last.date)!;
    r.mean = last.units;
    r.band = [last.units, last.units];
  }
  return [...byDate.values()].sort((a, b) => a.date.localeCompare(b.date));
}

export interface ForecastChartProps {
  history: SalesPoint[];
  forecast: ForecastPoint[];
  markers?: CalendarMarker[];
  /** Label for the band, e.g. "80% range". */
  bandLabel?: string;
  /** Forecast error shown in the subtitle, e.g. 0.23 for 23% WAPE. */
  wape?: number | null;
  unit?: string;
  title?: string;
  height?: number;
  bare?: boolean;
}

/**
 * Daily units sold, then the forecast with its range. Calendar events (holidays,
 * fasting, weather) are shaded spans; stockout days are marked because their sales
 * understate demand.
 */
export function ForecastChart({
  history,
  forecast,
  markers = [],
  bandLabel = "80% range",
  wape,
  unit = "units",
  title = "Demand forecast",
  height = 280,
  bare,
}: ForecastChartProps) {
  const rows = mergeRows(history, forecast);
  const today = forecast[0]?.date;
  const hasStockouts = history.some((h) => h.stockout);
  const legend: LegendItem[] = [
    { label: "Sold", color: ACTUAL, shape: "line" },
    { label: "Forecast", color: FORECAST, shape: "dashed" },
    { label: bandLabel, color: FORECAST, shape: "band" },
    ...(hasStockouts ? [{ label: "Stocked out", color: STOCKOUT, shape: "swatch" as const }] : []),
  ];

  return (
    <ChartCard
      bare={bare}
      title={title}
      subtitle={
        wape != null
          ? `Forecast error (WAPE) on held-out days: ${(wape * 100).toFixed(0)}%. Wider error means more safety stock.`
          : `Daily ${unit}, Addis Ababa days`
      }
      legend={legend}
      table={{
        columns: [
          { label: "Day" },
          { label: "Sold", align: "right" },
          { label: "Forecast", align: "right" },
          { label: "Range", align: "right" },
        ],
        rows: rows.map((r) => [
          r.date,
          r.units != null ? `${formatNumber(r.units)}${r.stockoutUnits != null ? " (stocked out)" : ""}` : "",
          r.mean != null && r.units == null ? formatNumber(r.mean) : "",
          r.band && r.units == null ? `${formatNumber(r.band[0])}–${formatNumber(r.band[1])}` : "",
        ]),
      }}
    >
      <ChartFrame height={height} label={`Line chart of daily ${unit} sold and forecast`}>
        {(width) => (
          <ComposedChart width={width} height={height} data={rows} margin={{ top: 18, right: 8, bottom: 4, left: 0 }}>
            <CartesianGrid {...GRID_PROPS} />
            {markers.map((m) => (
              <ReferenceArea
                key={`${m.kind}-${m.start}`}
                x1={m.start}
                x2={m.end ?? m.start}
                fill="var(--chart-ink-2)"
                fillOpacity={m.kind === "fasting" || m.kind === "season" ? 0.06 : 0.1}
                stroke="none"
                ifOverflow="visible"
                label={{ value: m.label, position: "insideTop", fill: "var(--chart-ink-2)", fontSize: 10, dy: -14 }}
              />
            ))}
            <XAxis
              {...AXIS_PROPS}
              dataKey="date"
              tickFormatter={(d: string) => formatDayShort(`${d}T12:00:00Z`)}
              minTickGap={28}
              axisLine={{ stroke: "var(--chart-axis)" }}
            />
            <YAxis {...AXIS_PROPS} width={36} allowDecimals={false} />
            {today && (
              <ReferenceLine
                x={today}
                stroke="var(--chart-ink-2)"
                strokeWidth={1.5}
                strokeDasharray="6 4"
                label={{ value: "Today", position: "insideTopLeft", fill: "var(--chart-ink-2)", fontSize: 11 }}
              />
            )}
            <Tooltip
              cursor={{ stroke: "var(--chart-axis)", strokeWidth: 1 }}
              content={(p: ChartTooltipProps) => {
                const row = p.payload?.[0]?.payload as Row | undefined;
                if (!p.active || !row) return null;
                const out: TooltipRow[] = [];
                if (row.units != null)
                  out.push({ key: "u", label: row.stockoutUnits != null ? "Sold · stocked out" : "Sold", value: formatNumber(row.units), color: row.stockoutUnits != null ? STOCKOUT : ACTUAL });
                if (row.mean != null && row.units == null)
                  out.push({ key: "f", label: "Forecast", value: formatNumber(row.mean), color: FORECAST, shape: "dashed" });
                if (row.band && row.units == null)
                  out.push({ key: "b", label: bandLabel, value: `${formatNumber(row.band[0])}–${formatNumber(row.band[1])}` });
                const events = markers.filter((m) => row.date >= m.start && row.date <= (m.end ?? m.start));
                return (
                  <TooltipBox
                    title={formatDayShort(`${row.date}T12:00:00Z`)}
                    rows={out}
                    footer={events.length ? events.map((e) => e.label).join(" · ") : undefined}
                  />
                );
              }}
            />
            <Area
              dataKey="band"
              stroke="none"
              fill="var(--chart-band)"
              isAnimationActive={false}
              activeDot={false}
              connectNulls={false}
            />
            <Line
              dataKey="units"
              stroke={ACTUAL}
              strokeWidth={2}
              dot={false}
              activeDot={{ r: 4, stroke: "var(--chart-surface)", strokeWidth: 2 }}
              isAnimationActive={false}
              connectNulls={false}
            />
            <Line
              dataKey="mean"
              stroke={FORECAST}
              strokeWidth={2}
              strokeDasharray="5 4"
              dot={false}
              activeDot={{ r: 4, stroke: "var(--chart-surface)", strokeWidth: 2 }}
              isAnimationActive={false}
              connectNulls={false}
            />
            {hasStockouts && (
              <Scatter
                dataKey="stockoutUnits"
                fill={STOCKOUT}
                stroke="var(--chart-surface)"
                strokeWidth={2}
                shape="circle"
                isAnimationActive={false}
              />
            )}
          </ComposedChart>
        )}
      </ChartFrame>
    </ChartCard>
  );
}
