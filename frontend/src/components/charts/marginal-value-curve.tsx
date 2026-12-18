"use client";

import { CartesianGrid, Line, LineChart, ReferenceLine, Tooltip, XAxis, YAxis } from "recharts";
import { formatBirrTick, formatETB, formatETBCompact } from "@/lib/format";
import { ChartCard, ChartFrame } from "./chart-card";
import { AXIS_PROPS, GRID_PROPS, type ChartTooltipProps, TooltipBox } from "./chart-tooltip";

/** One re-solve of the optimiser at a budget. All values in santim. */
export interface MarginalPoint {
  budget: number;
  protectedSales: number;
  protectedMargin: number;
}

/** Linear interpolation of a curve value at `x` (points sorted by budget). */
export function valueAt(points: MarginalPoint[], x: number, key: "protectedSales" | "protectedMargin"): number {
  if (points.length === 0) return 0;
  if (x <= points[0].budget) return points[0][key];
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1];
    const b = points[i];
    if (x <= b.budget) {
      const t = (x - a.budget) / (b.budget - a.budget || 1);
      return a[key] + t * (b[key] - a[key]);
    }
  }
  return points[points.length - 1][key];
}

/** What the next `step` santim of budget would protect, read off the curve. */
export function nextStepGain(points: MarginalPoint[], budget: number, step: number) {
  return {
    sales: valueAt(points, budget + step, "protectedSales") - valueAt(points, budget, "protectedSales"),
    margin: valueAt(points, budget + step, "protectedMargin") - valueAt(points, budget, "protectedMargin"),
  };
}

const SALES = "var(--series-1)";
const MARGIN = "var(--series-2)";

export interface MarginalValueCurveProps {
  points: MarginalPoint[];
  /** The budget the current plan was solved at, santim. */
  budget?: number | null;
  /** What the plan would spend with no budget limit, santim. */
  needed?: number | null;
  /** Step for the "next ETB X buys" line; defaults to ETB 10,000. */
  step?: number;
  height?: number;
  title?: string;
  bare?: boolean;
}

/**
 * Protected sales and protected margin against the weekly budget: each point is a
 * full re-solve of the buying plan. The slope is what the next birr buys; where it
 * flattens, more cash stops helping.
 */
export function MarginalValueCurve({
  points,
  budget,
  needed,
  step = 1_000_000,
  height = 260,
  title = "What more cash would buy",
  bare,
}: MarginalValueCurveProps) {
  const sorted = [...points].sort((a, b) => a.budget - b.budget);
  const gain = budget != null && sorted.length > 1 ? nextStepGain(sorted, budget, step) : null;

  return (
    <ChartCard
      bare={bare}
      title={title}
      subtitle={
        gain ? (
          <>
            The next {formatETB(step)} would protect about{" "}
            <span className="font-medium text-foreground">{formatETB(gain.sales)}</span> of sales (
            {formatETB(gain.margin)} margin).
          </>
        ) : (
          "Protected value at each weekly budget, one optimiser run per point"
        )
      }
      legend={[
        { label: "Protected sales", color: SALES, shape: "line" },
        { label: "Protected margin", color: MARGIN, shape: "line" },
      ]}
      table={{
        columns: [
          { label: "Budget" },
          { label: "Protected sales", align: "right" },
          { label: "Protected margin", align: "right" },
        ],
        rows: sorted.map((p) => [formatETB(p.budget), formatETB(p.protectedSales), formatETB(p.protectedMargin)]),
      }}
    >
      <ChartFrame height={height} label="Line chart of protected sales and margin against weekly budget">
        {(width) => (
          <LineChart width={width} height={height} data={sorted} margin={{ top: 16, right: 12, bottom: 4, left: 0 }}>
            <CartesianGrid {...GRID_PROPS} />
            <XAxis
              {...AXIS_PROPS}
              dataKey="budget"
              type="number"
              domain={["dataMin", "dataMax"]}
              tickFormatter={formatBirrTick}
              tickCount={6}
              axisLine={{ stroke: "var(--chart-axis)" }}
            />
            <YAxis {...AXIS_PROPS} tickFormatter={formatBirrTick} width={44} />
            <Tooltip
              cursor={{ stroke: "var(--chart-axis)", strokeWidth: 1 }}
              content={(p: ChartTooltipProps) => {
                const row = p.payload?.[0]?.payload as MarginalPoint | undefined;
                if (!p.active || !row) return null;
                return (
                  <TooltipBox
                    title={`Budget ${formatETB(row.budget)}`}
                    rows={[
                      { key: "s", label: "Protected sales", value: formatETB(row.protectedSales), color: SALES },
                      { key: "m", label: "Protected margin", value: formatETB(row.protectedMargin), color: MARGIN },
                    ]}
                  />
                );
              }}
            />
            {needed != null && (
              <ReferenceLine
                x={needed}
                stroke="var(--chart-ink-2)"
                strokeWidth={1.5}
                strokeDasharray="6 4"
                // second label row, so it never collides with the budget label
                label={{
                  value: `Plan needs ${formatETBCompact(needed)}`,
                  position: "insideTopLeft",
                  fill: "var(--chart-ink-2)",
                  fontSize: 11,
                  dy: 15,
                }}
              />
            )}
            {budget != null && (
              <ReferenceLine
                x={budget}
                stroke="var(--chart-ink)"
                strokeWidth={1.5}
                strokeDasharray="6 4"
                label={{
                  value: `Budget ${formatETBCompact(budget)}`,
                  position: "insideTopLeft",
                  fill: "var(--chart-ink)",
                  fontSize: 11,
                }}
              />
            )}
            <Line
              type="monotone"
              dataKey="protectedSales"
              name="Protected sales"
              stroke={SALES}
              strokeWidth={2}
              dot={false}
              activeDot={{ r: 4, stroke: "var(--chart-surface)", strokeWidth: 2 }}
              isAnimationActive={false}
            />
            <Line
              type="monotone"
              dataKey="protectedMargin"
              name="Protected margin"
              stroke={MARGIN}
              strokeWidth={2}
              dot={false}
              activeDot={{ r: 4, stroke: "var(--chart-surface)", strokeWidth: 2 }}
              isAnimationActive={false}
            />
          </LineChart>
        )}
      </ChartFrame>
    </ChartCard>
  );
}
