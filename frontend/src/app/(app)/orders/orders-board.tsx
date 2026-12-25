"use client";

import Link from "next/link";
import { ErrorState, LoadingBlock } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { useLiveUpdates } from "@/lib/api/live";
import { useOrders } from "@/lib/api/queries";
import type { OrderOut } from "@/lib/api/types";
import { useBranch } from "@/lib/branch";
import { daysUntil, formatDate, formatETB } from "@/lib/format";
import { PO_BOARD, PO_STATUS, statusMeta } from "@/lib/status";
import { cn } from "@/lib/utils";

function OrderCard({ o }: { o: OrderOut }) {
  const awaiting = ["confirmed", "partly_confirmed", "shipped"].includes(o.status);
  const overdue = awaiting && o.expected_at != null && daysUntil(o.expected_at) < 0;
  return (
    <Link
      href={`/orders/${o.id}`}
      className="block rounded-lg border bg-card p-3 shadow-xs transition-colors outline-none hover:border-foreground/20 focus-visible:ring-2 focus-visible:ring-ring"
    >
      <div className="flex items-start justify-between gap-2">
        <span className="font-mono text-[11px] text-muted-foreground">{o.reference}</span>
        <span className="text-xs font-semibold tnum">{formatETB(o.total_value)}</span>
      </div>
      <p className="mt-1 truncate text-[13px] font-medium">{o.supplier}</p>
      <p className="text-xs text-muted-foreground">{o.branch}</p>
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        <StatusBadge meta={statusMeta(PO_STATUS, o.status)} />
        {overdue && <StatusBadge tone="serious" label="Overdue" />}
        {o.origin === "replan" && <StatusBadge tone="info" label="Re-plan" />}
      </div>
      {o.expected_at && awaiting && (
        <p className={cn("mt-1.5 text-[11px]", overdue ? "text-serious-ink" : "text-muted-foreground")}>
          Expected {formatDate(o.expected_at)}
        </p>
      )}
    </Link>
  );
}

/** Purchase orders in columns by state, newest first within each column. */
export function OrdersBoard() {
  const q = useOrders();
  useLiveUpdates();
  const { scope } = useBranch();
  if (q.isPending) return <LoadingBlock height={360} />;
  if (q.isError)
    return (
      <div className="rounded-xl border bg-card">
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      </div>
    );
  const orders = q.data.filter((o) => scope === "all" || o.branch_id === scope);
  const cancelled = orders.filter((o) => o.status === "cancelled").length;

  return (
    <div className="space-y-3">
      <div className="-mx-4 overflow-x-auto px-4 pb-2 scrollbar-thin sm:mx-0 sm:px-0">
        <div className="grid min-w-[1080px] grid-cols-6 gap-3">
          {PO_BOARD.map((col) => {
            const items = orders
              .filter((o) => (col.statuses as string[]).includes(o.status))
              .sort((a, b) => b.created_at.localeCompare(a.created_at));
            return (
              <section key={col.key} aria-label={col.label} className="flex min-h-48 flex-col rounded-xl bg-subtle/70 ring-1 ring-border">
                <header className="flex items-center justify-between px-3 py-2.5">
                  <h2 className="text-xs font-semibold">{col.label}</h2>
                  <span className="rounded-full bg-muted px-1.5 text-[11px] text-muted-foreground tnum">{items.length}</span>
                </header>
                <div className="flex max-h-[70vh] flex-col gap-2 overflow-y-auto px-2 pb-2 scrollbar-thin">
                  {items.length === 0 ? (
                    <p className="px-1 py-4 text-center text-xs text-muted-foreground">None</p>
                  ) : (
                    items.map((o) => <OrderCard key={o.id} o={o} />)
                  )}
                </div>
              </section>
            );
          })}
        </div>
      </div>
      {cancelled > 0 && <p className="text-xs text-muted-foreground">{cancelled} cancelled orders are not shown on the board.</p>}
    </div>
  );
}
