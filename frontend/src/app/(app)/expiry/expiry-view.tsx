"use client";

import { Archive, ShieldAlert, ShieldCheck, TimerReset } from "lucide-react";
import { useMemo } from "react";
import { type Column, DataTable } from "@/components/data-table";
import { KpiCard, KpiGrid } from "@/components/kpi-card";
import { Panel } from "@/components/page";
import { EmptyState, ErrorState, LoadingRows } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { useExpiryRisk, useRecallHits, useRecalls } from "@/lib/api/queries";
import type { ExpiryRiskOut, RecallHitOut, RecallOut } from "@/lib/api/types";
import { useBranch } from "@/lib/branch";
import { formatDate, formatETB, formatNumber, formatPercent } from "@/lib/format";
import { BATCH_STATUS, RECALL_MATCH_STATUS, expiryMeta, statusMeta } from "@/lib/status";

const ACTION_LABEL: Record<string, string> = {
  return: "Return to supplier",
  transfer: "Transfer to a branch that sells it",
  discount: "Discount to clear",
  write_off: "Write off",
};

const MATCH_TYPE: Record<string, string> = {
  lot: "Lot number",
  ingredient: "Ingredient and strength",
  name: "Product name",
};

const CLASS_TONE = { "Class I": "critical", "Class II": "serious", "Class III": "warning" } as const;

function bestAction(r: ExpiryRiskOut) {
  return [...r.actions].filter((a) => a.kind !== "write_off").sort((a, b) => b.value - a.value)[0] ?? null;
}

const EXPIRY_COLUMNS: Column<ExpiryRiskOut>[] = [
  {
    id: "product",
    header: "Batch",
    primary: true,
    sortValue: (r) => r.product_name,
    cell: (r) => (
      <div className="min-w-0 max-w-[30ch]">
        <div className="truncate font-medium" title={r.product_name}>
          {r.product_name}
        </div>
        <div className="truncate text-xs text-muted-foreground">
          {r.branch_name} · lot {r.lot_number} · {formatNumber(r.qty)} units
        </div>
      </div>
    ),
  },
  {
    id: "expiry",
    header: "Expires",
    sortValue: (r) => r.days_left,
    cell: (r) => (
      <div className="whitespace-nowrap">
        <StatusBadge meta={expiryMeta(r.days_left)} />
        <div className="mt-0.5 text-xs text-muted-foreground">{formatDate(r.expiry_date)}</div>
      </div>
    ),
  },
  {
    id: "sell",
    header: "Sells in time",
    align: "right",
    sortValue: (r) => r.p_sell_all,
    cell: (r) => (
      <span title={`${formatNumber(Math.round(r.expected_unsold))} units expected unsold`}>{formatPercent(r.p_sell_all, 0)}</span>
    ),
    mobileLabel: "Chance it sells",
  },
  {
    id: "risk",
    header: "Value at risk",
    align: "right",
    sortValue: (r) => r.value_at_risk,
    cell: (r) => <span className="font-medium whitespace-nowrap">{formatETB(r.value_at_risk)}</span>,
  },
  {
    id: "return",
    header: "Return by",
    sortValue: (r) => r.return_days_left,
    cell: (r) =>
      r.return_deadline == null || r.return_days_left == null ? (
        <span className="text-muted-foreground">No return terms</span>
      ) : r.return_days_left < 0 ? (
        <span className="text-muted-foreground">Window closed {formatDate(r.return_deadline)}</span>
      ) : (
        <div className="whitespace-nowrap">
          <span className={r.return_days_left <= 30 ? "font-medium text-serious-ink" : undefined}>{formatDate(r.return_deadline)}</span>
          <div className="text-xs text-muted-foreground">{r.return_days_left} days left</div>
        </div>
      ),
  },
  {
    id: "action",
    header: "Best option",
    sortValue: (r) => bestAction(r)?.value ?? null,
    cell: (r) => {
      const a = bestAction(r);
      if (!a) return <span className="text-muted-foreground">Write off</span>;
      return (
        <div className="min-w-0" title={r.actions.map((x) => `${ACTION_LABEL[x.kind] ?? x.kind}: ${formatETB(x.value)}`).join("\n")}>
          <div className="truncate">{ACTION_LABEL[a.kind] ?? a.kind}</div>
          <div className="text-xs text-muted-foreground">
            recovers {formatETB(a.value)}
            {a.not_before
              ? ` · plan can move it from ${formatDate(a.not_before)}`
              : a.deadline && ` · by ${formatDate(a.deadline)}`}
          </div>
        </div>
      );
    },
  },
];

const HIT_COLUMNS: Column<RecallHitOut>[] = [
  {
    id: "product",
    header: "Batch",
    primary: true,
    cell: (h) => (
      <div className="min-w-0">
        <div className="truncate font-medium">{h.product_name}</div>
        <div className="text-xs text-muted-foreground">
          Lot <span className="font-mono">{h.lot_number}</span> · exp. {formatDate(h.expiry_date)}
        </div>
      </div>
    ),
  },
  { id: "branch", header: "Branch", sortValue: (h) => h.branch_name, cell: (h) => h.branch_name },
  { id: "qty", header: "Units", align: "right", sortValue: (h) => h.qty, cell: (h) => formatNumber(h.qty) },
  { id: "value", header: "Value", align: "right", sortValue: (h) => h.value, cell: (h) => <span className="whitespace-nowrap">{formatETB(h.value)}</span> },
  { id: "match", header: "Matched on", cell: (h) => MATCH_TYPE[h.match_type] ?? h.match_type.replace(/_/g, " "), hideOnMobile: true },
  {
    id: "status",
    header: "Status",
    sortValue: (h) => h.match_status,
    cell: (h) => (
      <div className="flex flex-wrap gap-1">
        <StatusBadge meta={statusMeta(RECALL_MATCH_STATUS, h.match_status)} />
        {h.batch_status !== h.match_status && <StatusBadge meta={statusMeta(BATCH_STATUS, h.batch_status)} />}
      </div>
    ),
  },
];

function RecallCard({ r }: { r: RecallOut }) {
  const { scope } = useBranch();
  const q = useRecallHits(r.id);
  const hits = (q.data ?? []).filter((h) => scope === "all" || h.branch_id === scope);
  const tone = CLASS_TONE[r.classification as keyof typeof CLASS_TONE] ?? "neutral";
  return (
    <div className="border-b last:border-b-0">
      <div className="space-y-1.5 px-4 py-3">
        <div className="flex flex-wrap items-center gap-1.5">
          <StatusBadge tone={tone} label={r.classification || "Recall"} />
          <span className="text-xs text-muted-foreground">
            {r.source.toUpperCase()} {r.external_id}
            {r.published_on && ` · ${formatDate(r.published_on)}`}
          </span>
        </div>
        <p className="text-sm font-medium">{r.product_description || r.ingredient}</p>
        <p className="text-xs leading-relaxed text-muted-foreground">{r.reason}</p>
        {r.lot_numbers.length > 0 && (
          <p className="text-xs text-muted-foreground">
            Lots: <span className="font-mono">{r.lot_numbers.map(String).join(", ")}</span>
          </p>
        )}
        <p className="text-xs">
          {formatNumber(r.matched_batches)} batches matched · {formatNumber(r.quarantined_batches)} quarantined
        </p>
      </div>
      {hits.length > 0 && <DataTable rows={hits} columns={HIT_COLUMNS} getRowId={(h) => h.match_id} cardsBelow="md" caption="Matched batches" />}
    </div>
  );
}

/** Expiry risk per batch with the best way out, and recall notices matched to our stock. */
export function ExpiryView() {
  const { scope } = useBranch();
  const risk = useExpiryRisk();
  const recalls = useRecalls();
  const hits = useRecallHits();

  const inScope = <T extends { branch_id: number }>(rows: T[] | undefined) =>
    (rows ?? []).filter((r) => scope === "all" || r.branch_id === scope);
  const riskRows = useMemo(() => inScope(risk.data), [risk.data, scope]); // eslint-disable-line react-hooks/exhaustive-deps
  const hitRows = useMemo(() => inScope(hits.data), [hits.data, scope]); // eslint-disable-line react-hooks/exhaustive-deps

  const atRisk = riskRows.reduce((s, r) => s + r.value_at_risk, 0);
  const closing = riskRows.filter((r) => r.return_days_left != null && r.return_days_left >= 0 && r.return_days_left <= 30).length;
  const quarantined = hitRows.filter((h) => h.batch_status === "quarantined").length;
  const review = hitRows.filter((h) => h.match_status === "open").length;

  return (
    <div className="space-y-5">
      <KpiGrid>
        <KpiCard label="Stock value at risk" value={risk.data ? formatETB(atRisk) : null} loading={risk.isPending} icon={Archive} hint={risk.data ? `${riskRows.length} batches unlikely to sell in time` : undefined} />
        <KpiCard
          label="Return windows closing"
          value={risk.data ? formatNumber(closing) : null}
          loading={risk.isPending}
          icon={TimerReset}
          tone={closing ? "serious" : undefined}
          hint="within 30 days"
        />
        <KpiCard
          label="Recalled batches quarantined"
          value={hits.data ? formatNumber(quarantined) : null}
          loading={hits.isPending}
          icon={ShieldCheck}
          tone={quarantined ? "critical" : undefined}
          hint="blocked from sale and transfer"
        />
        <KpiCard
          label="Recall matches to review"
          value={hits.data ? formatNumber(review) : null}
          loading={hits.isPending}
          icon={ShieldAlert}
          tone={review ? "warning" : undefined}
          hint="look-alike lots; stock is not blocked"
        />
      </KpiGrid>

      <Panel flush title="Recalls" description="openFDA enforcement notices matched to batches we hold; exact lot matches are quarantined in every branch">
        {recalls.isPending || hits.isPending ? (
          <LoadingRows rows={3} />
        ) : recalls.isError ? (
          <ErrorState error={recalls.error} onRetry={() => void recalls.refetch()} />
        ) : !recalls.data.length ? (
          <EmptyState compact icon={ShieldCheck} title="No recall notices">
            The nightly check found no recall for anything we stock.
          </EmptyState>
        ) : (
          recalls.data.map((r) => <RecallCard key={r.id} r={r} />)
        )}
      </Panel>

      <Panel flush title="Expiry risk" description="Chance each batch sells before it expires, from the forecast, with the option that recovers the most">
        {risk.isPending ? (
          <LoadingRows rows={6} />
        ) : risk.isError ? (
          <ErrorState error={risk.error} onRetry={() => void risk.refetch()} />
        ) : (
          <DataTable
            rows={riskRows}
            columns={EXPIRY_COLUMNS}
            getRowId={(r) => r.batch_id}
            initialSort={{ id: "risk", dir: "desc" }}
            filterText={(r) => `${r.product_name} ${r.branch_name} ${r.lot_number} ${r.supplier_name ?? ""}`}
            filterPlaceholder="Filter by product, branch, lot or supplier…"
            maxHeight="70vh"
            caption="Expiry risk"
            empty={<EmptyState compact title="No batch is at risk of expiring unsold" />}
          />
        )}
      </Panel>
    </div>
  );
}
