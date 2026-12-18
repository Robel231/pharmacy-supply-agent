"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Banknote, CalendarClock, PackageCheck, Play, ShieldCheck, Truck } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { BudgetSlider } from "@/components/budget-slider";
import { MarginalValueCurve, type MarginalPoint } from "@/components/charts/marginal-value-curve";
import { type Column, DataTable } from "@/components/data-table";
import { KpiCard, KpiGrid } from "@/components/kpi-card";
import { Panel } from "@/components/page";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { api, unwrap } from "@/lib/api/client";
import { isNotFound, qk, usePlanLatest, useTransferOrders } from "@/lib/api/queries";
import type { DeferredLine, PlanLine, PlanRunOut, TransferOrderOut } from "@/lib/api/types";
import { useSession } from "@/lib/auth/session";
import { useBranch } from "@/lib/branch";
import { formatETB, formatNumber } from "@/lib/format";
import { BINDING_LABEL, DEFERRED_REASON, TRANSFER_STATUS, plainWords, statusMeta } from "@/lib/status";
import { PlanLineSheet } from "./plan-line-sheet";

const lineKey = (l: PlanLine) => `${l.product_id}-${l.branch_id}-${l.supplier_id}`;

const nowrap = "block whitespace-nowrap";

function whyText(l: PlanLine): string {
  return l.why.binding.length
    ? l.why.binding.map((b) => plainWords(BINDING_LABEL, b)).join("; ")
    : `Covers a need of ${formatNumber(l.why.need_units)} units`;
}

const LINE_COLUMNS: Column<PlanLine>[] = [
  {
    id: "product",
    header: "Product",
    primary: true,
    sortValue: (l) => l.product,
    cell: (l) => (
      <span className="flex max-w-[34ch] min-w-0 items-center gap-1.5">
        <span className="truncate font-medium" title={l.product}>
          {l.product}
        </span>
        {l.is_controlled && <StatusBadge tone="serious" label="Controlled" />}
      </span>
    ),
  },
  { id: "branch", header: "Branch", width: "w-28", sortValue: (l) => l.branch, cell: (l) => <span className={nowrap}>{l.branch}</span> },
  {
    id: "supplier",
    header: "Supplier",
    width: "w-44",
    sortValue: (l) => l.supplier,
    cell: (l) => (
      <span className="block max-w-44 truncate whitespace-nowrap" title={l.supplier}>
        {l.supplier}
      </span>
    ),
  },
  { id: "class", header: "Class", width: "w-16", sortValue: (l) => `${l.abc ?? "Z"}${l.xyz ?? "Z"}`, cell: (l) => (l.abc ? `${l.abc}${l.xyz ?? ""}` : "—"), hideOnMobile: true },
  { id: "packs", header: "Packs", align: "right", width: "w-24", sortValue: (l) => l.packs, cell: (l) => <span className={nowrap}>{`${l.packs} × ${l.pack_size}`}</span> },
  { id: "cost", header: "Cost", align: "right", width: "w-32", sortValue: (l) => l.cost, cell: (l) => <span className={nowrap}>{formatETB(l.cost)}</span> },
  { id: "protected", header: "Protects", align: "right", width: "w-32", sortValue: (l) => l.protected_sales, cell: (l) => <span className={nowrap}>{formatETB(l.protected_sales)}</span> },
  {
    id: "why",
    header: "Why",
    hideOnMobile: true,
    cell: (l) => (
      <span className="block max-w-64 truncate text-xs text-muted-foreground" title={whyText(l)}>
        {whyText(l)}
      </span>
    ),
  },
];

const TRANSFER_COLUMNS: Column<TransferOrderOut>[] = [
  {
    id: "route",
    header: "Route",
    primary: true,
    sortValue: (t) => `${t.from_branch}${t.to_branch}`,
    cell: (t) => (
      <div className="min-w-0">
        <div className="font-medium whitespace-nowrap">
          {t.from_branch} → {t.to_branch}
        </div>
        <div className="text-xs text-muted-foreground">{t.reference}</div>
      </div>
    ),
  },
  {
    id: "lines",
    header: "Lines",
    align: "right",
    sortValue: (t) => t.lines,
    cell: (t) => (
      <span className="whitespace-nowrap" title={t.dropped_lines ? `${t.dropped_lines} small lines dropped` : undefined}>
        {formatNumber(t.lines)}
        {t.dropped_lines > 0 && <span className="text-xs text-muted-foreground"> (+{t.dropped_lines} dropped)</span>}
      </span>
    ),
  },
  { id: "units", header: "Units", align: "right", sortValue: (t) => t.units, cell: (t) => formatNumber(t.units) },
  { id: "value", header: "Value", align: "right", sortValue: (t) => t.value, cell: (t) => <span className="whitespace-nowrap">{formatETB(t.value)}</span> },
  { id: "protected", header: "Protects", align: "right", sortValue: (t) => t.protected_sales, cell: (t) => <span className="whitespace-nowrap">{formatETB(t.protected_sales)}</span> },
  { id: "status", header: "Status", sortValue: (t) => t.status, cell: (t) => <StatusBadge meta={statusMeta(TRANSFER_STATUS, t.status)} /> },
];

const DEFERRED_COLUMNS: Column<DeferredLine>[] = [
  { id: "product", header: "Product", primary: true, sortValue: (d) => d.product, cell: (d) => <span className="font-medium">{d.product}</span> },
  { id: "branch", header: "Branch", sortValue: (d) => d.branch, cell: (d) => d.branch },
  { id: "need", header: "Need", align: "right", sortValue: (d) => d.need_units, cell: (d) => `${formatNumber(d.need_units)} units` },
  { id: "cost", header: "First order", align: "right", sortValue: (d) => d.cost_of_first_order, cell: (d) => formatETB(d.cost_of_first_order) },
  { id: "reason", header: "Why not funded", hideOnMobile: true, cell: (d) => <span className="text-xs text-muted-foreground">{plainWords(DEFERRED_REASON, d.reason)}</span> },
];

function WhatIf({ plan }: { plan: PlanRunOut }) {
  const [budget, setBudget] = useState(plan.budget);
  const whatIf = useMutation({
    mutationFn: (santim: number) => unwrap(api.POST("/api/v1/plan/what-if", { body: { budget_etb: santim / 100 } })),
    onError: (e) => toast.error(e.message),
  });
  const r = whatIf.data;
  const max = Math.max(plan.needs ?? 0, plan.budget, ...plan.curve.map((c) => c.budget)) * 1.1;
  return (
    <div className="space-y-4">
      <BudgetSlider
        value={budget}
        onChange={setBudget}
        onCommit={(v) => whatIf.mutate(v)}
        max={Math.ceil(max / 500_000) * 500_000}
        needed={plan.needs}
        saved={plan.weekly_budget}
        solving={whatIf.isPending}
      />
      {r ? (
        <dl className="grid grid-cols-2 gap-3 rounded-lg bg-subtle p-3 text-xs">
          <div>
            <dt className="text-muted-foreground">Spend at {formatETB(r.budget)}</dt>
            <dd className="mt-0.5 text-sm font-semibold tnum">{formatETB(r.spend)}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Protected sales</dt>
            <dd className="mt-0.5 text-sm font-semibold tnum">
              {formatETB(r.protected_sales)}
              <span className="ml-1 text-xs font-normal text-muted-foreground">
                ({formatETB(r.protected_sales - plan.protected_sales, { sign: true })})
              </span>
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Protected margin</dt>
            <dd className="mt-0.5 text-sm font-semibold tnum">{formatETB(r.protected_margin)}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Lines</dt>
            <dd className="mt-0.5 text-sm font-semibold tnum">{r.lines_count}</dd>
          </div>
          <p className="col-span-2 text-muted-foreground">A what-if re-solve: nothing is ordered or saved.</p>
        </dl>
      ) : (
        <p className="text-xs text-muted-foreground">Release the slider to re-solve the plan at that budget. Nothing is ordered.</p>
      )}
    </div>
  );
}

function RunPlanButton() {
  const qc = useQueryClient();
  const run = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/plan/run", { body: { force: false } })),
    onSuccess: () => {
      toast.success("Morning plan queued. It appears here when the worker finishes.");
      setTimeout(() => void qc.invalidateQueries({ queryKey: qk.planLatest }), 15_000);
    },
    onError: (e) => toast.error(e.message),
  });
  return (
    <Button onClick={() => run.mutate()} disabled={run.isPending || run.isSuccess}>
      <Play /> {run.isSuccess ? "Queued" : "Run the morning plan"}
    </Button>
  );
}

export function PlanView() {
  const plan = usePlanLatest();
  const tos = useTransferOrders();
  const { isOwner } = useSession();
  const { scope } = useBranch();
  const [selected, setSelected] = useState<PlanLine | null>(null);

  if (plan.isPending)
    return (
      <div className="space-y-5">
        <LoadingBlock height={96} />
        <LoadingBlock height={320} />
      </div>
    );
  if (plan.isError) {
    if (isNotFound(plan.error))
      return (
        <div className="rounded-xl border bg-card">
          <EmptyState icon={CalendarClock} title="No plan has run yet" action={isOwner ? <RunPlanButton /> : undefined}>
            The morning plan runs at 06:00 Addis time: forecast, buying plan under the budget, requests for quotes and transfers.
          </EmptyState>
        </div>
      );
    return (
      <div className="rounded-xl border bg-card">
        <ErrorState error={plan.error} onRetry={() => void plan.refetch()} />
      </div>
    );
  }

  const p = plan.data;
  const inScope = <T extends { branch_id: number }>(x: T) => scope === "all" || x.branch_id === scope;
  const lines = p.lines.filter(inScope);
  const deferred = p.deferred.filter(inScope);
  const transfers = (tos.data ?? []).filter(
    (t) => t.plan_run_id === p.id && t.status !== "cancelled" && (scope === "all" || t.from_branch_id === scope || t.to_branch_id === scope),
  );
  const transferLines = transfers.reduce((s, t) => s + t.lines, 0);
  const droppedLines = transfers.reduce((s, t) => s + t.dropped_lines, 0);
  const curve: MarginalPoint[] = p.curve.map((c) => ({ budget: c.budget, protectedSales: c.protected_sales, protectedMargin: c.protected_margin }));

  return (
    <div className="space-y-5">
      <KpiGrid>
        <KpiCard label="Plan spend" value={formatETB(p.spend)} icon={Banknote} hint={`of ${formatETB(p.budget)} budget`} />
        <KpiCard label="Protected sales" value={formatETB(p.protected_sales)} icon={ShieldCheck} hint="expected sales this plan serves" />
        <KpiCard label="Protected margin" value={formatETB(p.protected_margin)} icon={PackageCheck} hint="gross margin on those sales" />
        <KpiCard
          label="Transfer orders"
          value={tos.data ? formatNumber(transfers.length) : null}
          loading={tos.isPending}
          icon={Truck}
          hint={tos.data ? `${formatNumber(transferLines)} lines · ${formatNumber(droppedLines)} small lines dropped` : undefined}
        />
      </KpiGrid>

      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_380px]">
        {curve.length > 1 ? (
          <MarginalValueCurve points={curve} budget={p.budget} needed={p.needs} />
        ) : (
          <Panel title="What more cash would buy">
            <EmptyState compact title="No curve for this plan run" />
          </Panel>
        )}
        <Panel title="Try another budget" description={`Plan of ${p.plan_date}, solved in ${p.solve_seconds.toFixed(1)} s`}>
          <WhatIf key={p.id} plan={p} />
        </Panel>
      </div>

      <Panel flush title="Plan lines" description="Select a line for the solver's reasons and the suppliers it rejected">
        <DataTable
          rows={lines}
          columns={LINE_COLUMNS}
          getRowId={lineKey}
          filterText={(l) => `${l.product} ${l.generic} ${l.supplier} ${l.branch}`}
          filterPlaceholder="Filter by product, supplier or branch…"
          initialSort={{ id: "protected", dir: "desc" }}
          onRowClick={setSelected}
          selectedId={selected ? lineKey(selected) : null}
          maxHeight={560}
          empty={<EmptyState compact title="No purchase lines for this branch" />}
        />
      </Panel>

      <div className="grid gap-5 2xl:grid-cols-2">
        <Panel
          flush
          title="Transfer orders"
          description="Stock moved before buying: one order per route; lines too small to be worth the trip are dropped"
        >
          {tos.isError ? (
            <ErrorState compact error={tos.error} onRetry={() => void tos.refetch()} />
          ) : (
            <DataTable
              rows={transfers}
              columns={TRANSFER_COLUMNS}
              getRowId={(t) => t.id}
              initialSort={{ id: "protected", dir: "desc" }}
              maxHeight={420}
              empty={<EmptyState compact title={tos.isPending ? "Loading transfer orders…" : "No transfers in this plan"} />}
            />
          )}
        </Panel>
        <Panel flush title="Not funded at this budget" description="Needs the budget could not cover: the stockout risk that remains">
          <DataTable
            rows={deferred}
            columns={DEFERRED_COLUMNS}
            getRowId={(d) => `${d.product_id}-${d.branch_id}`}
            filterText={(d) => `${d.product} ${d.branch}`}
            filterPlaceholder="Filter unfunded needs…"
            initialSort={{ id: "cost", dir: "desc" }}
            maxHeight={420}
            empty={<EmptyState compact title="Everything needed is funded" />}
          />
        </Panel>
      </div>

      <PlanLineSheet line={selected} planId={p.id} onClose={() => setSelected(null)} />
    </div>
  );
}
