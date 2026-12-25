"use client";

import { Archive, Clock, PackageX, PiggyBank, Timer, TrendingDown } from "lucide-react";
import { useMemo, useState } from "react";
import { BudgetSlider } from "@/components/budget-slider";
import { TrendChart } from "@/components/charts/trend-chart";
import { KpiCard, KpiGrid } from "@/components/kpi-card";
import { Panel } from "@/components/page";
import { ErrorState, LoadingBlock } from "@/components/states";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { Button } from "@/components/ui/button";
import { useBacktest } from "@/lib/api/queries";
import type { BacktestArm, BacktestOut } from "@/lib/api/types";
import { formatDate, formatETB, formatNumber, formatPercent } from "@/lib/format";

type Row = { label: string; key: keyof BacktestArm; fmt: (v: number) => string; lowerIsBetter: boolean };

const ROWS: Row[] = [
  { label: "Lost sales", key: "lost_sales_value", fmt: (v) => formatETB(v), lowerIsBetter: true },
  { label: "Lost margin", key: "lost_margin", fmt: (v) => formatETB(v), lowerIsBetter: true },
  { label: "Fill rate", key: "fill_rate", fmt: (v) => formatPercent(v, 1), lowerIsBetter: false },
  { label: "Stockout days, all lines", key: "stockout_days", fmt: formatNumber, lowerIsBetter: true },
  { label: "Stockout days, A items", key: "stockout_days_a", fmt: formatNumber, lowerIsBetter: true },
  { label: "Expired stock", key: "expired_value", fmt: (v) => formatETB(v), lowerIsBetter: true },
  { label: "Average stock value", key: "avg_inventory_value", fmt: (v) => formatETB(v), lowerIsBetter: true },
  { label: "Purchase spend", key: "purchase_spend", fmt: (v) => formatETB(v), lowerIsBetter: true },
  { label: "Supplier orders", key: "supplier_orders", fmt: formatNumber, lowerIsBetter: true },
  { label: "Transfer lines", key: "transfer_lines", fmt: formatNumber, lowerIsBetter: false },
  { label: "Transfer cost", key: "transfer_cost", fmt: (v) => formatETB(v), lowerIsBetter: true },
  { label: "Staff hours", key: "staff_hours", fmt: (v) => formatNumber(Math.round(v)), lowerIsBetter: true },
];

function vs(agent: string, baseline: string) {
  return `Agent ${agent} · habit ${baseline}`;
}

function Results({ r }: { r: BacktestOut }) {
  const a = r.agent;
  const b = r.baseline;
  const daily = useMemo(() => {
    const out: { date: string; agent: number; baseline: number; agentLost: number; baselineLost: number }[] = [];
    for (const d of r.daily) {
      const prev = out.at(-1);
      out.push({
        date: d.day,
        agent: d.agent_inventory,
        baseline: d.baseline_inventory,
        agentLost: (prev?.agentLost ?? 0) + d.agent_lost_sales,
        baselineLost: (prev?.baselineLost ?? 0) + d.baseline_lost_sales,
      });
    }
    return out;
  }, [r.daily]);

  return (
    <>
      <KpiGrid>
        <KpiCard
          label="Money saved, 90 days"
          value={formatETB(r.savings.total_money)}
          icon={PiggyBank}
          hint="Margin kept + expiry avoided + holding cost − transfer cost"
        />
        <KpiCard label="Lost sales" value={formatETB(a.lost_sales_value)} icon={TrendingDown} hint={`Habit lost ${formatETB(b.lost_sales_value)}`} />
        <KpiCard
          label="Stockout days, A items"
          value={formatNumber(a.stockout_days_a)}
          icon={PackageX}
          tone={a.stockout_days_a > 0 ? "warning" : undefined}
          hint={`Habit ${formatNumber(b.stockout_days_a)}`}
        />
        <KpiCard label="Expired stock" value={formatETB(a.expired_value)} icon={Archive} hint={`Habit ${formatETB(b.expired_value)}`} />
        <KpiCard
          label="Staff hours"
          value={formatNumber(Math.round(a.staff_hours))}
          icon={Clock}
          hint={`Habit ${formatNumber(Math.round(b.staff_hours))}, ordering and chasing`}
        />
      </KpiGrid>

      <div className="grid gap-5 xl:grid-cols-2">
        <TrendChart
          title="Stock value over time"
          subtitle="Cash tied up in stock each day"
          data={daily}
          format="etb"
          series={[
            { key: "agent", label: "Agent", slot: 0 },
            { key: "baseline", label: "Habit baseline", slot: 1 },
          ]}
          dashed={["baseline"]}
        />
        <TrendChart
          title="Lost sales, cumulative"
          subtitle="Sales missed because the shelf was empty"
          data={daily}
          format="etb"
          series={[
            { key: "agentLost", label: "Agent", slot: 0 },
            { key: "baselineLost", label: "Habit baseline", slot: 1 },
          ]}
          dashed={["baselineLost"]}
        />
      </div>

      <Panel flush title="Agent against habit" description={vs("policy", "fixed min/max, one preferred supplier")}>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[480px] text-[13px]">
            <thead>
              <tr className="text-xs text-muted-foreground">
                <th className="h-9 border-b px-4 text-left font-medium">Measure</th>
                <th className="h-9 border-b px-4 text-right font-medium">Agent</th>
                <th className="h-9 border-b px-4 text-right font-medium">Habit baseline</th>
                <th className="h-9 border-b px-4 text-right font-medium">Difference</th>
              </tr>
            </thead>
            <tbody>
              {ROWS.map((row) => {
                const av = a[row.key];
                const bv = b[row.key];
                const diff = av - bv;
                const better = diff === 0 ? null : row.lowerIsBetter ? diff < 0 : diff > 0;
                return (
                  <tr key={row.key} className="border-b last:border-0">
                    <td className="h-9 px-4">{row.label}</td>
                    <td className="h-9 px-4 text-right tnum">{row.fmt(av)}</td>
                    <td className="h-9 px-4 text-right text-muted-foreground tnum">{row.fmt(bv)}</td>
                    <td
                      className={`h-9 px-4 text-right font-medium tnum ${better === null ? "text-muted-foreground" : better ? "text-success-ink" : "text-critical-ink"}`}
                    >
                      {diff === 0 ? "same" : `${diff > 0 ? "+" : "−"}${row.fmt(Math.abs(diff))}`}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Panel>
    </>
  );
}

/** Replay of the last 90 days: the agent's policy against ordering by habit, re-run on demand. */
export function BacktestView() {
  const [serviceLevel, setServiceLevel] = useState<number | null>(null);
  const [slDraft, setSlDraft] = useState(0.95);
  const [budget, setBudget] = useState<number | null>(null);
  const [budgetDraft, setBudgetDraft] = useState<number | null>(null);
  const [transfers, setTransfers] = useState(true);
  const q = useBacktest({ serviceLevel, weeklyBudget: budget, transfers });
  const r = q.data;
  // the habit baseline's cash is the weekly budget of a run without an explicit budget
  const [habitBudget, setHabitBudget] = useState<number | null>(null);
  if (r && budget == null && habitBudget !== r.weekly_budget) setHabitBudget(r.weekly_budget);
  const shownBudget = budgetDraft ?? r?.weekly_budget ?? 0;
  const max = Math.max((habitBudget ?? 0) * 2, 100_000_00);

  return (
    <div className="space-y-5">
      <Panel
        title="Scenario"
        description={
          r
            ? `${formatNumber(r.products)} products × ${formatNumber(r.lines / r.products)} branches, ${r.window_days} days from ${formatDate(r.window_start)}`
            : "Service level target and weekly budget for the agent"
        }
        actions={
          r && (
            <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground tnum" title="Time the backend took for this run">
              <Timer aria-hidden className="size-3.5" />
              {q.isFetching
                ? "Running…"
                : r.cached
                  ? `Cached result · run took ${(r.prepare_seconds + r.run_seconds).toFixed(1)} s`
                  : `Ran in ${(r.prepare_seconds + r.run_seconds).toFixed(1)} s`}
            </span>
          )
        }
      >
        <div className="grid gap-6 md:grid-cols-2">
          <div className="space-y-3">
            <div className="flex items-baseline justify-between gap-2">
              <span className="text-xs font-medium">Service level target</span>
              <span className="text-sm font-semibold tnum">
                {serviceLevel == null && slDraft === 0.95 ? "Per class (your settings)" : formatPercent(slDraft, 1)}
              </span>
            </div>
            <Slider
              value={[slDraft]}
              min={0.8}
              max={0.99}
              step={0.005}
              disabled={q.isFetching}
              aria-label="Service level target"
              onValueChange={(v) => setSlDraft(typeof v === "number" ? v : (v[0] ?? 0.95))}
              onValueCommitted={(v) => setServiceLevel(typeof v === "number" ? v : (v[0] ?? 0.95))}
            />
            <div className="flex items-center justify-between text-[11px] text-muted-foreground">
              <span>80%</span>
              {serviceLevel != null && (
                <Button
                  variant="link"
                  size="sm"
                  className="h-auto p-0 text-[11px]"
                  onClick={() => {
                    setServiceLevel(null);
                    setSlDraft(0.95);
                  }}
                >
                  Use per-class levels
                </Button>
              )}
              <span>99%</span>
            </div>
          </div>
          <BudgetSlider
            label="Weekly budget for the agent"
            value={shownBudget}
            max={max}
            min={0}
            step={50_000}
            saved={habitBudget}
            savedLabel="Habit cash"
            disabled={!r || q.isFetching}
            solving={q.isFetching}
            onChange={setBudgetDraft}
            onCommit={(v) => setBudget(v)}
          />
        </div>
        <label className="mt-5 flex items-center justify-between gap-4 border-t pt-4">
          <span className="space-y-0.5">
            <span className="block text-xs font-medium">Transfers between branches</span>
            <span className="block text-xs text-muted-foreground">
              {transfers
                ? "The agent may move stock from a branch that can spare it. Turn off to see it buy only."
                : "The agent only buys from suppliers. Turn on to let it move stock between branches."}
            </span>
          </span>
          <Switch
            checked={transfers}
            onCheckedChange={setTransfers}
            disabled={q.isFetching}
            aria-label="Transfers between branches"
          />
        </label>
        {!r && q.isFetching && (
          <p className="mt-4 text-xs text-muted-foreground">The first run prepares 90 days of forecasts; it takes about 20 seconds.</p>
        )}
      </Panel>

      {q.isError && !r ? (
        <Panel flush>
          <ErrorState error={q.error} onRetry={() => void q.refetch()} />
        </Panel>
      ) : !r ? (
        <div className="space-y-5">
          <LoadingBlock height={110} />
          <LoadingBlock height={280} />
        </div>
      ) : (
        <div className={q.isFetching ? "space-y-5 opacity-60 transition-opacity" : "space-y-5"} aria-busy={q.isFetching}>
          <Results r={r} />
        </div>
      )}
    </div>
  );
}
