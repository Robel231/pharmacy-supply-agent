"use client";

import { Mail } from "lucide-react";
import Link from "next/link";
import { type Column, DataTable } from "@/components/data-table";
import { EmailThread } from "@/components/email-thread";
import { EventTimeline } from "@/components/event-timeline";
import { PageHeader, Panel } from "@/components/page";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { buttonVariants } from "@/components/ui/button";
import { emailView, orderTimeline } from "@/lib/api/mappers";
import { isNotFound, useOrder } from "@/lib/api/queries";
import type { OrderDetail as Order } from "@/lib/api/types";
import { formatDate, formatETB, formatNumber } from "@/lib/format";
import { PO_STATUS, statusMeta } from "@/lib/status";

type Line = Order["lines"][number];

const LINE_COLUMNS: Column<Line>[] = [
  { id: "product", header: "Product", primary: true, sortValue: (l) => l.product, cell: (l) => <span className="font-medium">{l.product}</span> },
  { id: "ordered", header: "Ordered", align: "right", sortValue: (l) => l.packs * l.pack_size, cell: (l) => `${l.packs} × ${l.pack_size}` },
  {
    id: "confirmed",
    header: "Confirmed",
    align: "right",
    sortValue: (l) => l.qty_confirmed,
    cell: (l) =>
      l.qty_confirmed == null ? (
        "—"
      ) : (
        <span className={l.qty_confirmed < l.packs * l.pack_size ? "font-medium text-warning-ink" : undefined}>{formatNumber(l.qty_confirmed)}</span>
      ),
  },
  { id: "received", header: "Received", align: "right", sortValue: (l) => l.qty_received, cell: (l) => (l.qty_received == null ? "—" : formatNumber(l.qty_received)) },
  { id: "price", header: "Price/pack", align: "right", sortValue: (l) => l.price_per_pack, cell: (l) => formatETB(l.price_per_pack, { cents: true }) },
  { id: "value", header: "Value", align: "right", sortValue: (l) => l.packs * l.price_per_pack, cell: (l) => formatETB(l.packs * l.price_per_pack) },
];

export function OrderDetailView({ id }: { id: number }) {
  const q = useOrder(id);
  if (q.isPending)
    return (
      <div className="space-y-5">
        <LoadingBlock height={60} />
        <LoadingBlock height={300} />
      </div>
    );
  if (q.isError && isNotFound(q.error))
    return (
      <div className="space-y-5">
        <PageHeader title="Order not found" />
        <div className="rounded-xl border bg-card">
          <EmptyState
            title={`There is no purchase order #${id}`}
            action={
              <Link href="/orders" className={buttonVariants({ variant: "outline", size: "sm" })}>
                Back to orders
              </Link>
            }
          />
        </div>
      </div>
    );
  if (q.isError)
    return (
      <div className="space-y-5">
        <PageHeader title="Order" />
        <div className="rounded-xl border bg-card">
          <ErrorState error={q.error} onRetry={() => void q.refetch()} />
        </div>
      </div>
    );
  const o = q.data;
  return (
    <div className="space-y-5">
      <PageHeader
        title={o.reference}
        description={`${o.supplier} → ${o.branch} · ${formatETB(o.total_value)}`}
        meta={
          <>
            <StatusBadge meta={statusMeta(PO_STATUS, o.status)} size="md" />
            {o.origin !== "plan" && <StatusBadge tone="neutral" icon={null} label={`Origin: ${o.origin}`} />}
            {o.expected_at && <span className="text-xs text-muted-foreground">Expected {formatDate(o.expected_at)}</span>}
          </>
        }
      />
      {o.notes && <p className="rounded-lg border bg-card px-3 py-2 text-[13px] text-muted-foreground">{o.notes}</p>}
      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_400px]">
        <div className="min-w-0 space-y-5">
          <Panel flush title="Lines" description={`${o.lines.length} products`}>
            <DataTable rows={o.lines} columns={LINE_COLUMNS} getRowId={(l) => l.id} initialSort={{ id: "value", dir: "desc" }} />
          </Panel>
          <Panel title="Email thread" description="Outbound from the agent; supplier replies are read as data only">
            {o.mail.length ? (
              <EmailThread messages={o.mail.map(emailView)} />
            ) : (
              <EmptyState compact icon={Mail} title="No emails on this order">
                {o.origin === "manual" ? "This order was placed outside the agent." : "Mail appears once the order is sent."}
              </EmptyState>
            )}
          </Panel>
        </div>
        <Panel title="Timeline" description="State changes, follow-ups and timeouts">
          {o.events.length ? <EventTimeline events={orderTimeline(o)} /> : <EmptyState compact title="No events yet" />}
        </Panel>
      </div>
    </div>
  );
}
