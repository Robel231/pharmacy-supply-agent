"use client";

import { Area, CartesianGrid, ComposedChart, Line, ReferenceArea, ReferenceLine, Scatter, Tooltip, XAxis, YAxis } from "recharts";
import { formatDayShort, formatUnits } from "@/lib/format";
import { ChartCard, ChartFrame, type LegendItem } from "./chart-card";
import { AXIS_PROPS, GRID_PROPS, type ChartTooltipProps, TooltipBox, type TooltipRow } from "./chart-tooltip";
import { placeLabels } from "./marker-labels";

/** A past day: units sold, and whether the shelf was empty (sales understate demand). */
export interface SalesPoint {
  date: string; // YYYY-MM-DD, Addis day
  /** Null when no sales were recorded that day: a gap in the line, not a zero. */
  units: number | null;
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
  /** Full name, for the tooltip. */
  label: string;
  /** Text above the plot; defaults to `label`, and null leaves only the shading. */
  shortLabel?: string | null;
  kind: "holiday" | "fasting" | "season" | "local_event" | "weather";
}

interface Row {
  date: string;
  units?: number;
  unrecorded?: boolean;
  stockoutUnits?: number;
  mean?: number;
  band?: [number, number];
}

const ACTUAL = "var(--series-1)";
const FORECAST = "var(--series-1)";
const STOCKOUT = "var(--tone-critical)";

const Y_AXIS_WIDTH = 36;
const MARGIN_RIGHT = 8;
const LANE_HEIGHT = 14;

function mergeRows(history: SalesPoint[], forecast: ForecastPoint[]): Row[] {
  const byDate = new Map<string, Row>();
  for (const h of history) {
    byDate.set(
      h.date,
      h.units === null
        ? { date: h.date, unrecorded: true }
        : { date: h.date, units: h.units, stockoutUnits: h.stockout ? h.units : undefined },
    );
  }
  for (const f of forecast) {
    const row = byDate.get(f.date) ?? { date: f.date };
    row.mean = f.mean;
    row.band = [f.low, f.high];
    byDate.set(f.date, row);
  }
  // join the lines: the last actual day also starts the forecast line
  const last = history[history.length - 1];
  if (last && last.units !== null && forecast.length && byDate.get(last.date)?.mean === undefined) {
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
 * fasting, weather) are shaded, with their names in lanes above the plot where there is
 * room and in the tooltip always. Stockout days are marked because their sales
 * understate demand; days without recorded sales are left open.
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
  const index = new Map(rows.map((r, i) => [r.date, i]));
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
        rows: rows.map((r) => {
          const ahead = r.units == null && !r.unrecorded;
          return [
            r.date,
            r.unrecorded ? "not recorded" : r.units != null ? `${formatUnits(r.units)}${r.stockoutUnits != null ? " (stocked out)" : ""}` : "",
            r.mean != null && ahead ? formatUnits(r.mean) : "",
            r.band && ahead ? `${formatUnits(r.band[0])}–${formatUnits(r.band[1])}` : "",
          ];
        }),
      }}
    >
      <ChartFrame height={height} label={`Line chart of daily ${unit} sold and forecast`}>
        {(width) => {
          // days sit at even steps from the first to the last pixel of the plot
          const step = (width - Y_AXIS_WIDTH - MARGIN_RIGHT) / Math.max(1, rows.length - 1);
          const at = (date: string) => Y_AXIS_WIDTH + (index.get(date) ?? 0) * step;
          const shown = markers.filter((m) => index.has(m.start) && index.has(m.end ?? m.start));
          const { labels, lanes } = placeLabels(
            shown.flatMap((m) => {
              const text = m.shortLabel === undefined ? m.label : m.shortLabel;
              return text === null ? [] : [{ text, x: (at(m.start) + at(m.end ?? m.start)) / 2 }];
            }),
            { left: 0, right: width },
          );
          return (
            <ComposedChart
              width={width}
              height={height}
              data={rows}
              margin={{ top: 6 + lanes * LANE_HEIGHT, right: MARGIN_RIGHT, bottom: 4, left: 0 }}
            >
              <CartesianGrid {...GRID_PROPS} />
              {shown.map((m) => {
                const key = `${m.kind}-${m.label}-${m.start}`;
                const opacity = m.kind === "fasting" || m.kind === "season" ? 0.06 : 0.12;
                // an area over a single day has no width, so one day is a bar one day wide
                return m.end == null || m.end === m.start ? (
                  <ReferenceLine key={key} x={m.start} stroke="var(--chart-ink-2)" strokeOpacity={opacity} strokeWidth={Math.max(4, step)} />
                ) : (
                  <ReferenceArea key={key} x1={m.start} x2={m.end} fill="var(--chart-ink-2)" fillOpacity={opacity} stroke="none" ifOverflow="visible" />
                );
              })}
              {labels.map((l) => (
                <text
                  key={`${l.text}-${l.x}`}
                  x={l.x}
                  y={LANE_HEIGHT * (l.lane + 1) - 3}
                  textAnchor="middle"
                  fill="var(--chart-ink-2)"
                  fontSize={10}
                >
                  {l.text}
                </text>
              ))}
              <XAxis
                {...AXIS_PROPS}
                dataKey="date"
                tickFormatter={(d: string) => formatDayShort(`${d}T12:00:00Z`)}
                minTickGap={28}
                axisLine={{ stroke: "var(--chart-axis)" }}
              />
              <YAxis {...AXIS_PROPS} width={Y_AXIS_WIDTH} allowDecimals={false} />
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
                    out.push({ key: "u", label: row.stockoutUnits != null ? "Sold · stocked out" : "Sold", value: formatUnits(row.units), color: row.stockoutUnits != null ? STOCKOUT : ACTUAL });
                  if (row.mean != null && row.units == null)
                    out.push({ key: "f", label: "Forecast", value: formatUnits(row.mean), color: FORECAST, shape: "dashed" });
                  if (row.band && row.units == null)
                    out.push({ key: "b", label: bandLabel, value: `${formatUnits(row.band[0])}–${formatUnits(row.band[1])}` });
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
          );
        }}
      </ChartFrame>
    </ChartCard>
  );
}
