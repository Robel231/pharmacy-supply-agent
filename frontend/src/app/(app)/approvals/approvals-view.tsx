"use client";

import { Inbox } from "lucide-react";
import { useState } from "react";
import { ConnectedActionCard, PendingActionList } from "@/components/connected/action-list";
import { SourcingActivity } from "@/components/connected/sourcing-activity";
import { EmptyState, ErrorState, LoadingRows } from "@/components/states";
import { useLiveUpdates } from "@/lib/api/live";
import { useActions } from "@/lib/api/queries";
import type { components } from "@/lib/api/schema";
import { cn } from "@/lib/utils";

type Status = components["schemas"]["ActionStatus"];
const TABS: { key: Status | "pending"; label: string }[] = [
  { key: "pending", label: "Awaiting approval" },
  { key: "executed", label: "Done" },
  { key: "rejected", label: "Rejected" },
  { key: "withdrawn", label: "Withdrawn" },
  { key: "failed", label: "Failed" },
  { key: "forbidden", label: "Forbidden" },
];

function DecidedList({ status }: { status: Status }) {
  const q = useActions(status);
  if (q.isPending) return <LoadingRows rows={3} />;
  if (q.isError) return <ErrorState compact error={q.error} onRetry={() => void q.refetch()} />;
  if (q.data.length === 0) return <EmptyState compact icon={Inbox} title="No actions in this state" />;
  return (
    <div className="space-y-3">
      {q.data.map((a) => (
        <ConnectedActionCard key={a.id} action={a} />
      ))}
    </div>
  );
}

export function ApprovalsView() {
  const [tab, setTab] = useState<(typeof TABS)[number]["key"]>("pending");
  const pending = useActions("pending_approval");
  useLiveUpdates();
  return (
    <div className="space-y-4">
      <div role="tablist" aria-label="Action status" className="-mx-1 flex gap-1 overflow-x-auto px-1 pb-1 scrollbar-thin">
        {TABS.map((t) => (
          <button
            key={t.key}
            role="tab"
            type="button"
            aria-selected={tab === t.key}
            onClick={() => setTab(t.key)}
            className={cn(
              "flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-3 text-[13px] font-medium transition-colors",
              tab === t.key ? "bg-card text-foreground shadow-xs ring-1 ring-border" : "text-muted-foreground hover:text-foreground",
            )}
          >
            {t.label}
            {t.key === "pending" && pending.data && (
              <span className="rounded-full bg-pending/12 px-1.5 text-[11px] text-pending-ink tnum">{pending.data.length}</span>
            )}
          </button>
        ))}
      </div>
      {tab === "pending" ? (
        <>
          <SourcingActivity />
          <PendingActionList />
        </>
      ) : (
        <DecidedList status={tab} />
      )}
    </div>
  );
}
