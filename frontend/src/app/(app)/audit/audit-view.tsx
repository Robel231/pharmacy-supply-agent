"use client";

import { useMemo, useState } from "react";
import { type Column, DataTable } from "@/components/data-table";
import { Panel } from "@/components/page";
import { ErrorState, LoadingRows } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { useAudit } from "@/lib/api/queries";
import type { AuditOut } from "@/lib/api/types";
import { formatDateTime, formatNumber } from "@/lib/format";
import { POLICY_DECISION, statusMeta } from "@/lib/status";

const EVENT_LABEL: Record<string, string> = {
  morning_plan: "Morning plan",
  replanned: "Re-planned",
  action_proposed: "Action proposed",
  action_approved: "Action approved",
  action_rejected: "Action rejected",
  action_withdrawn: "Action withdrawn",
  action_executed: "Action executed",
  action_failed: "Action failed",
  approval_refused_by_policy: "Approval refused by policy",
  chat_tool_calls: "Chat question",
  settings_changed: "Settings changed",
  inbound_parsed: "Supplier email read",
  inbound_parse_failed: "Supplier email unreadable",
  inbound_unmatched: "Email matched no order",
  inbound_sender_mismatch: "Sender did not match supplier",
  owner_notified: "Owner notified",
  sourcing_awarded: "Quote awarded",
  transfer_dispatched: "Transfer dispatched",
  transfer_received: "Transfer received",
};

function eventLabel(e: string): string {
  return EVENT_LABEL[e] ?? e.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
}

function actor(row: AuditOut): string {
  const a = row.inputs?.actor;
  if (typeof a === "string") {
    if (a.startsWith("job:")) return `Job · ${a.slice(4).replace(/_/g, " ")}`;
    if (a.startsWith("user:")) return `User #${a.slice(5)}`;
    return a;
  }
  return row.approver_id != null ? `User #${row.approver_id}` : "System";
}

/** Cost is stored in micro-dollars (1 USD = 1,000,000). */
function formatCost(micros: number): string {
  if (micros === 0) return "–";
  const usd = micros / 1_000_000;
  return usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(2)}`;
}

function firstLine(s: string | null | undefined): string {
  if (!s) return "";
  const i = s.indexOf("\n");
  return i === -1 ? s : `${s.slice(0, i)}…`;
}

const COLUMNS: Column<AuditOut>[] = [
  {
    id: "time",
    header: "Time",
    cell: (r) => <span className="whitespace-nowrap text-muted-foreground tnum">{formatDateTime(r.created_at)}</span>,
    sortValue: (r) => r.created_at,
    width: "w-40",
  },
  {
    id: "event",
    header: "Event",
    primary: true,
    cell: (r) => <span className="font-medium whitespace-nowrap">{eventLabel(r.event)}</span>,
    sortValue: (r) => r.event,
  },
  {
    id: "summary",
    header: "Reasoning",
    cell: (r) => (
      <span className="line-clamp-1 max-w-[42ch] text-muted-foreground" title={r.reasoning_summary ?? undefined}>
        {firstLine(r.reasoning_summary) || "–"}
      </span>
    ),
    hideOnMobile: true,
  },
  {
    id: "action",
    header: "Action",
    cell: (r) => (r.action_id != null ? <span className="tnum">#{r.action_id}</span> : <span className="text-muted-foreground">–</span>),
    sortValue: (r) => r.action_id,
  },
  {
    id: "policy",
    header: "Policy",
    cell: (r) => {
      if (!r.policy_decision) return <span className="text-muted-foreground">–</span>;
      const m = statusMeta(POLICY_DECISION, r.policy_decision);
      return <StatusBadge tone={m.tone} label={m.label} />;
    },
    sortValue: (r) => r.policy_decision ?? null,
  },
  { id: "actor", header: "By", cell: (r) => <span className="whitespace-nowrap">{actor(r)}</span>, hideOnMobile: true },
  {
    id: "tokens",
    header: "Tokens",
    align: "right",
    cell: (r) => (r.tokens_in + r.tokens_out > 0 ? formatNumber(r.tokens_in + r.tokens_out) : "–"),
    sortValue: (r) => r.tokens_in + r.tokens_out,
  },
  {
    id: "cost",
    header: "Cost",
    align: "right",
    cell: (r) => formatCost(r.cost_usd_micros),
    sortValue: (r) => r.cost_usd_micros,
  },
];

function Json({ label, value }: { label: string; value: unknown }) {
  return (
    <section className="space-y-1.5">
      <h3 className="text-xs font-medium text-muted-foreground">{label}</h3>
      <pre className="max-h-80 overflow-auto rounded-md border bg-subtle p-3 font-mono text-[11px] leading-relaxed scrollbar-thin">
        {JSON.stringify(value, null, 2)}
      </pre>
    </section>
  );
}

function AuditSheet({ row, onClose }: { row: AuditOut | null; onClose: () => void }) {
  return (
    <Sheet open={row !== null} onOpenChange={(o) => !o && onClose()}>
      <SheetContent side="right" className="w-full gap-0 overflow-y-auto p-0 sm:max-w-xl">
        {row && (
          <>
            <SheetHeader className="border-b px-5 py-4">
              <SheetTitle className="pr-8">{eventLabel(row.event)}</SheetTitle>
              <SheetDescription>
                {formatDateTime(row.created_at)} · {actor(row)} · entry #{row.id}
              </SheetDescription>
              <div className="flex flex-wrap items-center gap-1.5 pt-1">
                {row.policy_decision && (
                  <StatusBadge {...statusMeta(POLICY_DECISION, row.policy_decision)} />
                )}
                {row.action_id != null && <StatusBadge tone="neutral" icon={null} label={`Action #${row.action_id}`} />}
              </div>
            </SheetHeader>
            <div className="space-y-5 px-5 py-4">
              <dl className="grid grid-cols-3 gap-3 text-sm">
                <div>
                  <dt className="text-xs text-muted-foreground">Tokens in</dt>
                  <dd className="mt-0.5 font-medium tnum">{formatNumber(row.tokens_in)}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">Tokens out</dt>
                  <dd className="mt-0.5 font-medium tnum">{formatNumber(row.tokens_out)}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">Model cost</dt>
                  <dd className="mt-0.5 font-medium tnum">{formatCost(row.cost_usd_micros)}</dd>
                </div>
              </dl>
              {row.reasoning_summary && (
                <section className="space-y-1.5">
                  <h3 className="text-xs font-medium text-muted-foreground">Reasoning</h3>
                  <p className="text-[13px] leading-relaxed whitespace-pre-wrap">{row.reasoning_summary}</p>
                </section>
              )}
              {row.tool_calls.length > 0 && <Json label={`Tool calls (${row.tool_calls.length})`} value={row.tool_calls} />}
              <Json label="Inputs" value={row.inputs} />
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}

/** The audit trail: one row per decision, proposal, approval, execution and agent call. */
export function AuditView() {
  const q = useAudit();
  const [event, setEvent] = useState("all");
  const [open, setOpen] = useState<AuditOut | null>(null);

  const events = useMemo(() => [...new Set((q.data ?? []).map((r) => r.event))].sort(), [q.data]);
  const rows = useMemo(() => (q.data ?? []).filter((r) => event === "all" || r.event === event), [q.data, event]);

  return (
    <Panel flush>
      {q.isPending ? (
        <LoadingRows rows={8} />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : (
        <DataTable
          rows={rows}
          columns={COLUMNS}
          getRowId={(r) => r.id}
          initialSort={{ id: "time", dir: "desc" }}
          filterText={(r) => `${eventLabel(r.event)} ${r.reasoning_summary ?? ""} ${r.action_id ?? ""} ${actor(r)}`}
          filterPlaceholder="Search reasoning, action, actor…"
          onRowClick={setOpen}
          selectedId={open?.id ?? null}
          maxHeight="calc(100dvh - 15rem)"
          caption="Audit log"
          toolbar={
            <label className="flex items-center gap-2 text-xs text-muted-foreground">
              Event
              <select
                value={event}
                onChange={(e) => setEvent(e.target.value)}
                className="h-8 rounded-md border bg-background px-2 text-[13px] text-foreground"
              >
                <option value="all">All events ({q.data.length})</option>
                {events.map((e) => (
                  <option key={e} value={e}>
                    {eventLabel(e)}
                  </option>
                ))}
              </select>
            </label>
          }
        />
      )}
      <AuditSheet row={open} onClose={() => setOpen(null)} />
    </Panel>
  );
}
