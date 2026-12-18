"use client";

import { CalendarClock, CircleDollarSign, Hourglass, PiggyBank, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { StackedBarChart } from "@/components/charts/stacked-bar-chart";
import { PendingActionList } from "@/components/connected/action-list";
import { KpiCard, KpiGrid } from "@/components/kpi-card";
import { Panel } from "@/components/page";
import { EmptyState, ErrorState, LoadingBlock, LoadingRows } from "@/components/states";
import { buttonVariants } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { isNotFound, useActions, useBacktest, useBriefings, usePlanLatest, useTransferOrders } from "@/lib/api/queries";
import type { PlanRunOut } from "@/lib/api/types";
import { useSession } from "@/lib/auth/session";
import { useBranch } from "@/lib/branch";
import { formatETB, formatETBCompact } from "@/lib/format";

function NoPlanYet() {
  return (
    <EmptyState compact icon={CalendarClock} title="No plan has run yet">
      The morning plan runs at 06:00 Addis time. An owner can also run it from the buying plan page.
    </EmptyState>
  );
}

/** Per branch: lines this plan buys, lines it covers by transfer, and needs it could not fund. */
function RiskByBranch({ plan }: { plan: PlanRunOut }) {
  const { scope } = useBranch();
  const tos = useTransferOrders();
  const rows = new Map<number, { category: string; bought: number; transfer: number; deferred: number }>();
  const row = (id: number, name: string) => {
    if (!rows.has(id)) rows.set(id, { category: name, bought: 0, transfer: 0, deferred: 0 });
    return rows.get(id)!;
  };
  for (const l of plan.lines) row(l.branch_id, l.branch).bought += 1;
  // transfer lines as the orders carry them (small lines are dropped when orders are built)
  for (const t of tos.data ?? []) if (t.plan_run_id === plan.id && t.status !== "cancelled") row(t.to_branch_id, t.to_branch).transfer += t.lines;
  for (const d of plan.deferred) row(d.branch_id, d.branch).deferred += 1;
  const data = [...rows]
    .filter(([id]) => scope === "all" || id === scope)
    .map(([, r]) => r)
    .sort((a, b) => a.category.localeCompare(b.category));
  if (data.length === 0) return <EmptyState compact title="Nothing to restock at this branch today" />;
  return (
    <StackedBarChart
      bare
      orientation="rows"
      data={data}
      series={[
        { key: "bought", label: "Bought in this plan", slot: 0 },
        { key: "transfer", label: "Covered by transfer", slot: 2 },
        { key: "deferred", label: "Not funded: stockout risk", slot: 7 },
      ]}
      subtitle="Product lines below their reorder point, by how this week's plan covers them"
    />
  );
}

function CashPlan({ plan }: { plan: PlanRunOut }) {
  const needs = plan.needs ?? plan.spend;
  const pct = (v: number, of: number) => (of > 0 ? Math.min(100, (v / of) * 100) : 0);
  return (
    <div className="space-y-4">
      <dl className="grid grid-cols-3 gap-3 text-xs">
        <div>
          <dt className="text-muted-foreground">Needs</dt>
          <dd className="mt-0.5 text-sm font-semibold tnum">{formatETBCompact(needs)}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Budget</dt>
          <dd className="mt-0.5 text-sm font-semibold tnum">{formatETBCompact(plan.budget)}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Planned spend</dt>
          <dd className="mt-0.5 text-sm font-semibold tnum">{formatETBCompact(plan.spend)}</dd>
        </div>
      </dl>
      <div className="space-y-1.5">
        <div className="flex justify-between text-xs text-muted-foreground">
          <span>Budget covers</span>
          <span className="tnum">{Math.round(pct(plan.budget, needs))}% of needs</span>
        </div>
        <Progress value={pct(plan.budget, needs)} aria-label="Share of needs the budget covers" />
      </div>
      {plan.next_10k && (
        <p className="rounded-lg bg-subtle p-3 text-xs leading-relaxed">
          The next ETB 10,000 would protect about{" "}
          <span className="font-semibold">{formatETB(plan.next_10k.extra_sales)}</span> more sales (
          {formatETB(plan.next_10k.extra_margin)} margin)
          {plan.next_10k.products.length > 0 && <>, mostly {plan.next_10k.products.slice(0, 3).join(", ")}</>}.
        </p>
      )}
    </div>
  );
}

function Briefing() {
  const { user } = useSession();
  const q = useBriefings();
  if (q.isPending) return <LoadingRows rows={4} />;
  if (q.isError)
    return isNotFound(q.error) ? <NoPlanYet /> : <ErrorState compact error={q.error} onRetry={() => void q.refetch()} />;
  const audience = user?.role === "branch_staff" && user.branch_id != null ? `branch:${user.branch_id}` : "owner";
  const b = q.data.find((x) => x.audience === audience) ?? q.data[0];
  if (!b) return <NoPlanYet />;
  return (
    <div className="space-y-3">
      <p className="text-sm font-semibold">{b.headline}</p>
      <ul className="space-y-2 text-[13px] leading-relaxed text-foreground/90">
        {b.items.map((item, i) => (
          <li key={i} className="flex gap-2.5">
            <span aria-hidden className="mt-2 size-1 shrink-0 rounded-full bg-muted-foreground/60" />
            <span>{item}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function DashboardView() {
  const plan = usePlanLatest();
  const pending = useActions("pending_approval");
  const backtest = useBacktest({ serviceLevel: null, weeklyBudget: null });
  const p = plan.data;
  const planMissing = plan.isError && isNotFound(plan.error);
  const planBody = (render: (p: PlanRunOut) => React.ReactNode, height = 200) =>
    plan.isPending ? (
      <LoadingBlock height={height} />
    ) : planMissing ? (
      <NoPlanYet />
    ) : plan.isError ? (
      <ErrorState compact error={plan.error} onRetry={() => void plan.refetch()} />
    ) : (
      render(plan.data)
    );

  return (
    <>
      <KpiGrid>
        <KpiCard
          label="Protected sales this week"
          value={p ? formatETB(p.protected_sales) : null}
          loading={plan.isPending}
          icon={ShieldCheck}
          hint={p ? `${formatETB(p.protected_margin)} margin` : undefined}
        />
        <KpiCard
          label="Plan needs"
          value={p ? formatETB(p.needs ?? p.spend) : null}
          loading={plan.isPending}
          icon={CircleDollarSign}
          tone={p && (p.needs ?? 0) > p.budget ? "warning" : undefined}
          hint={p ? `budget ${formatETB(p.budget)}` : undefined}
        />
        <KpiCard
          label="Awaiting approval"
          value={pending.data ? String(pending.data.length) : null}
          loading={pending.isPending}
          icon={Hourglass}
          tone={pending.data?.length ? "pending" : undefined}
          hint={pending.data ? formatETB(pending.data.reduce((s, a) => s + a.value, 0)) + " in value" : undefined}
        />
        <KpiCard
          label="Saved this month"
          value={backtest.data ? formatETB(Math.round((backtest.data.savings.total_money * 30) / backtest.data.window_days)) : null}
          loading={backtest.isPending}
          icon={PiggyBank}
          hint={
            backtest.data
              ? `90-day backtest estimate, per 30 days (${formatETB(backtest.data.savings.total_money)} over ${backtest.data.window_days} days)`
              : backtest.isError
                ? "Backtest unavailable"
                : "90-day backtest estimate"
          }
        />
      </KpiGrid>

      <div className="grid gap-5 xl:grid-cols-3">
        <div className="min-w-0 space-y-5 xl:col-span-2">
          <Panel title="Risk by branch" description={p ? `Plan of ${p.plan_date}` : "From today's plan"}>
            {planBody((pl) => <RiskByBranch plan={pl} />)}
          </Panel>
          <Panel
            title="Awaiting your approval"
            description="Highest value first"
            actions={
              <Link href="/approvals" className={buttonVariants({ variant: "ghost", size: "sm" })}>
                View all
              </Link>
            }
          >
            <PendingActionList limit={3} />
          </Panel>
        </div>
        <div className="min-w-0 space-y-5">
          <Panel title="Cash plan this week" description="What the plan needs against the budget">
            {planBody((pl) => <CashPlan plan={pl} />, 160)}
          </Panel>
          <Panel title="Today's briefing" description="The same text goes out on Telegram">
            <Briefing />
          </Panel>
        </div>
      </div>
    </>
  );
}
