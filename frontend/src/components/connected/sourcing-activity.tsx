"use client";

import { Panel } from "@/components/page";
import { StatusBadge } from "@/components/status-badge";
import { rfqWaiting } from "@/lib/api/pace";
import { useActions, useRfqs } from "@/lib/api/queries";
import type { RFQOut } from "@/lib/api/types";
import { RFQ_STATUS, statusMeta } from "@/lib/status";

/** What happened with one supplier, in words. A counter-offer waiting for the owner is said to be so. */
function progress(r: RFQOut, counterPending: boolean): string {
  // One per product: a second round quotes the same products again.
  const prices = new Set(r.quotes.map((x) => x.product_id)).size;
  const read = `${prices} price${prices === 1 ? "" : "s"} read`;
  switch (r.status) {
    case "draft":
      return "Request waits for your approval";
    case "sent":
      return "Request sent, waiting for the reply";
    case "countered":
      return `${read}, counter-offer sent, waiting for the reply`;
    case "quoted":
      return counterPending ? `${read}, counter-offer waits for your approval` : `${read}, nothing to negotiate`;
    case "awarded":
      return `${read}, order placed with this supplier`;
    case "declined":
      return "Cannot supply";
    default:
      return r.quotes.length ? `${read}, not chosen` : "No quote";
  }
}

/**
 * The latest round of quote requests, supplier by supplier, while it is running. It polls
 * (see pace.ts), so a reply shows here seconds after it arrives.
 */
export function SourcingActivity() {
  const q = useRfqs();
  const pending = useActions("pending_approval");
  const latest = q.data?.find((r) => r.sent_at)?.sourcing_ref;
  const rfqs = (q.data ?? []).filter((r) => r.sourcing_ref === latest).sort((a, b) => a.supplier.localeCompare(b.supplier));
  const running = rfqs.some((r) => rfqWaiting(r) || r.status === "quoted");
  if (!latest || !running) return null;
  const waiting = rfqs.filter(rfqWaiting).length;
  const countered = new Set((pending.data ?? []).filter((a) => a.kind === "counter_offer").map((a) => a.payload.rfq_id));
  return (
    <Panel
      flush
      title="Quotes in progress"
      description={
        waiting > 0
          ? `Waiting for ${waiting} of ${rfqs.length} suppliers. Replies are read as they arrive and this page updates on its own.`
          : "Every supplier has answered. Orders are placed once the counter-offers below are decided."
      }
    >
      <ul className="divide-y" aria-live="polite">
        {rfqs.map((r) => (
          <li key={r.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2.5">
            <span className="min-w-0 flex-1 basis-48 truncate text-[13px] font-medium">{r.supplier}</span>
            <span className="order-last min-w-0 basis-full text-xs text-muted-foreground sm:order-none sm:basis-auto">
              {progress(r, countered.has(r.id))}
            </span>
            <StatusBadge meta={statusMeta(RFQ_STATUS, r.status)} />
          </li>
        ))}
      </ul>
    </Panel>
  );
}
