"use client";

import Link from "next/link";
import { type ScoreMetric, SupplierScorecard } from "@/components/charts/supplier-scorecard";
import { type Column, DataTable } from "@/components/data-table";
import { PageHeader, Panel } from "@/components/page";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { buttonVariants } from "@/components/ui/button";
import { useRfqs, useSuppliers } from "@/lib/api/queries";
import type { RFQOut, SupplierOut } from "@/lib/api/types";
import { formatDateTime, formatETB } from "@/lib/format";
import { QUOTE_STATUS, RFQ_STATUS, statusMeta } from "@/lib/status";

const PERSONA: Record<string, string> = {
  cheap_slow: "Cheap but slow",
  reliable_pricey: "Reliable but pricey",
  short_dated: "Sends short-dated stock",
  partial_confirmer: "Often confirms partly",
  balanced: "Balanced",
  injection: "Untrusted emails",
};

function median(xs: (number | null)[]): number | null {
  const v = xs.filter((x): x is number => x != null).sort((a, b) => a - b);
  if (!v.length) return null;
  const m = Math.floor(v.length / 2);
  return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2;
}

function metricsFor(s: SupplierOut, all: SupplierOut[]): ScoreMetric[] {
  const none = s.deliveries === 0;
  return [
    { key: "ontime", label: "On-time delivery", value: none ? null : s.on_time_rate, benchmark: median(all.map((x) => x.on_time_rate)), scaleMax: 1, format: "percent", betterWhen: "higher", detail: `from ${s.deliveries} deliveries` },
    { key: "fill", label: "Fill rate", value: none ? null : s.fill_rate, benchmark: median(all.map((x) => x.fill_rate)), scaleMax: 1, format: "percent", betterWhen: "higher" },
    { key: "lead", label: "Lead time", value: none ? null : s.lead_time_mean, benchmark: median(all.map((x) => x.lead_time_mean)), scaleMax: Math.max(...all.map((x) => x.lead_time_mean + x.lead_time_std), 1), format: "days", betterWhen: "lower", detail: `± ${s.lead_time_std.toFixed(1)} d spread · promises ${s.promised_lead_time_days} d` },
    { key: "price", label: "Price vs median quote", value: s.price_index, benchmark: 1, scaleMax: 1.5, format: "ratio", betterWhen: "lower", detail: `${s.quotes} quotes` },
    { key: "response", label: "Reply time", value: s.response_hours_median, benchmark: median(all.map((x) => x.response_hours_median)), scaleMax: Math.max(...all.map((x) => x.response_hours_median ?? 0), 1), format: "hours", betterWhen: "lower" },
    { key: "short", label: "Short-dated deliveries", value: none ? null : s.short_dated_rate, benchmark: median(all.map((x) => x.short_dated_rate)), scaleMax: Math.max(0.3, ...all.map((x) => x.short_dated_rate)), format: "percent", betterWhen: "lower" },
  ];
}

function Scorecard({ s, all, link }: { s: SupplierOut; all: SupplierOut[]; link?: boolean }) {
  const card = (
    <SupplierScorecard
      name={s.supplier}
      subtitle={`${PERSONA[s.persona] ?? s.persona} · min order ${formatETB(s.min_order_value)}`}
      badge={
        <span className="flex shrink-0 items-center gap-1.5">
          {s.preferred && <StatusBadge tone="success" label="Preferred" />}
          <span className="rounded-md bg-muted px-1.5 py-0.5 text-xs font-semibold tnum" title="Overall score">
            {(s.score * 100).toFixed(0)}
          </span>
        </span>
      }
      metrics={metricsFor(s, all)}
      className={link ? "h-full transition-colors group-hover:border-foreground/20" : undefined}
    />
  );
  return link ? (
    <Link href={`/suppliers/${s.supplier_id}`} className="group block rounded-xl outline-none focus-visible:ring-2 focus-visible:ring-ring">
      {card}
    </Link>
  ) : (
    card
  );
}

const RFQ_COLUMNS: Column<RFQOut>[] = [
  { id: "ref", header: "Request", primary: true, sortValue: (r) => r.reference, cell: (r) => <span className="font-mono text-xs">{r.reference}</span> },
  { id: "supplier", header: "Supplier", sortValue: (r) => r.supplier, cell: (r) => r.supplier },
  { id: "status", header: "Status", sortValue: (r) => r.status, cell: (r) => <StatusBadge meta={statusMeta(RFQ_STATUS, r.status)} /> },
  { id: "lines", header: "Products", align: "right", sortValue: (r) => r.lines.length, cell: (r) => r.lines.length },
  { id: "round", header: "Round", align: "right", sortValue: (r) => r.round, cell: (r) => r.round },
  {
    id: "quotes",
    header: "Quotes",
    cell: (r) =>
      r.quotes.length === 0 ? (
        <span className="text-xs text-muted-foreground">None yet</span>
      ) : (
        <span className="flex flex-wrap gap-1">
          {r.quotes.slice(0, 3).map((q) => (
            <StatusBadge key={q.id} meta={statusMeta(QUOTE_STATUS, q.status)} label={`${statusMeta(QUOTE_STATUS, q.status).label} ${formatETB(q.price_per_pack)}`} />
          ))}
          {r.quotes.length > 3 && <span className="text-xs text-muted-foreground">+{r.quotes.length - 3}</span>}
        </span>
      ),
  },
  { id: "sent", header: "Sent", sortValue: (r) => r.sent_at, cell: (r) => (r.sent_at ? formatDateTime(r.sent_at) : "Not sent") },
];

function RfqTable({ supplierId }: { supplierId?: number }) {
  const q = useRfqs();
  if (q.isPending) return <LoadingBlock height={200} />;
  if (q.isError) return <ErrorState compact error={q.error} onRetry={() => void q.refetch()} />;
  const rows = supplierId == null ? q.data : q.data.filter((r) => r.supplier_id === supplierId);
  return (
    <DataTable
      rows={rows}
      columns={supplierId == null ? RFQ_COLUMNS : RFQ_COLUMNS.filter((c) => c.id !== "supplier")}
      getRowId={(r) => r.id}
      filterText={(r) => `${r.reference} ${r.supplier} ${r.lines.map((l) => l.product).join(" ")}`}
      filterPlaceholder="Filter by reference, supplier or product…"
      initialSort={{ id: "sent", dir: "desc" }}
      maxHeight={480}
      empty={<EmptyState compact title="No requests for quotes yet" />}
    />
  );
}

export function SuppliersView() {
  const q = useSuppliers();
  return (
    <div className="space-y-5">
      {q.isPending ? (
        <LoadingBlock height={320} />
      ) : q.isError ? (
        <div className="rounded-xl border bg-card">
          <ErrorState error={q.error} onRetry={() => void q.refetch()} />
        </div>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {[...q.data]
            .sort((a, b) => b.score - a.score)
            .map((s) => (
              <Scorecard key={s.supplier_id} s={s} all={q.data} link />
            ))}
        </div>
      )}
      <p className="text-xs text-muted-foreground">The tick on each bar is the median across suppliers. Scores come from delivery history and quotes.</p>
      <Panel flush title="Requests for quotes" description="Quotes received, counter-offers and awards">
        <RfqTable />
      </Panel>
    </div>
  );
}

export function SupplierDetailView({ id }: { id: number }) {
  const q = useSuppliers();
  if (q.isPending) return <LoadingBlock height={320} />;
  if (q.isError)
    return (
      <div className="space-y-5">
        <PageHeader title="Supplier" />
        <div className="rounded-xl border bg-card">
          <ErrorState error={q.error} onRetry={() => void q.refetch()} />
        </div>
      </div>
    );
  const s = q.data.find((x) => x.supplier_id === id);
  if (!s)
    return (
      <div className="space-y-5">
        <PageHeader title="Supplier not found" />
        <div className="rounded-xl border bg-card">
          <EmptyState
            title={`There is no supplier #${id}`}
            action={
              <Link href="/suppliers" className={buttonVariants({ variant: "outline", size: "sm" })}>
                Back to suppliers
              </Link>
            }
          />
        </div>
      </div>
    );
  return (
    <div className="space-y-5">
      <PageHeader title={s.supplier} description={`${s.email} · promises ${s.promised_lead_time_days} days`} />
      <div className="grid gap-5 xl:grid-cols-[380px_minmax(0,1fr)]">
        <Scorecard s={s} all={q.data} />
        <Panel flush title="Requests for quotes and their quotes">
          <RfqTable supplierId={id} />
        </Panel>
      </div>
    </div>
  );
}
