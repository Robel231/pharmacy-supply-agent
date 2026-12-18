import type { Metadata } from "next";
import { PageBody, PageHeader, Panel } from "@/components/page";
import { PendingEndpoint } from "@/components/states";
import { PO_BOARD } from "@/lib/status";

export const metadata: Metadata = { title: "Orders" };

export default function OrdersPage() {
  return (
    <PageBody>
      <PageHeader
        title="Orders"
        description="Every purchase order by state, from draft to matched. Open one for its lines, event timeline and supplier email thread."
      />

      <Panel flush>
        <PendingEndpoint needs="orders" compact />
      </Panel>

      {/* The board's columns are fixed by the order state machine; cards fill in from the API. */}
      <div className="-mx-4 overflow-x-auto px-4 pb-2 scrollbar-thin sm:mx-0 sm:px-0">
        <div className="grid min-w-[960px] grid-cols-6 gap-3">
          {PO_BOARD.map((col) => (
            <section key={col.key} aria-label={col.label} className="flex min-h-48 flex-col rounded-xl border border-dashed bg-subtle/60">
              <header className="flex items-center justify-between px-3 py-2.5">
                <h2 className="text-xs font-semibold">{col.label}</h2>
                <span className="text-xs text-muted-foreground tnum" title="No data yet">
                  —
                </span>
              </header>
              <p className="px-3 text-[11px] leading-relaxed text-muted-foreground">
                {col.statuses.map((s) => s.replace(/_/g, " ")).join(", ")}
              </p>
            </section>
          ))}
        </div>
      </div>
    </PageBody>
  );
}
