"use client";

import { CheckCheck } from "lucide-react";
import { useState } from "react";
import { ActionCard, type ActionView } from "@/components/action-card";
import { EmptyState, ErrorState, LoadingRows } from "@/components/states";
import { useActionDetail, useActions, useDecideAction } from "@/lib/api/queries";
import type { ActionOut } from "@/lib/api/types";
import { useSession } from "@/lib/auth/session";

function origin(createdBy: string): string {
  if (createdBy.startsWith("job:")) return createdBy.slice(4).replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
  if (createdBy.startsWith("user:")) return "Requested by staff";
  return createdBy;
}

function str(v: unknown): string | null {
  return typeof v === "string" && v ? v : null;
}

/** Map the API's action to the card's view model. */
export function toActionView(a: ActionOut, detail?: { why: string | null; tokens: { tokensIn: number; tokensOut: number } | null }): ActionView {
  const facts: { label: string; value: string }[] = [];
  const to = str(a.payload.to);
  const ref = str(a.payload.reference);
  if (to) facts.push({ label: "To", value: to });
  if (ref) facts.push({ label: "Reference", value: ref });
  facts.push({ label: "Origin", value: origin(a.created_by) });
  const body = str(a.payload.body);
  return {
    id: a.id,
    kind: a.kind,
    title: a.summary,
    value: a.value || null,
    status: a.status,
    policy: {
      decision: a.policy_decision ?? "needs_approval",
      reasons: a.policy_reasons.map((r) => ({ ...r, effect: r.effect as "auto" | "needs_approval" | "forbidden" })),
    },
    why: detail?.why ?? (a.error ? `Failed: ${a.error}` : null),
    facts,
    createdAt: a.created_at,
    tokenCost: detail?.tokens ?? null,
    preview: body ? { heading: str(a.payload.subject) ?? "Message to send", body } : null,
  };
}

/** One action, loading its audit trail (reasoning, tokens) when "Why" opens. */
export function ConnectedActionCard({ action }: { action: ActionOut }) {
  const { isOwner, status } = useSession();
  const [opened, setOpened] = useState(false);
  const detail = useActionDetail(action.id, opened);
  const decide = useDecideAction();
  const audit = detail.data?.audit ?? [];
  const reasoning = audit.map((a) => a.reasoning_summary).find(Boolean) ?? null;
  const tokensIn = audit.reduce((s, a) => s + a.tokens_in, 0);
  const tokensOut = audit.reduce((s, a) => s + a.tokens_out, 0);
  const busy = decide.isPending && decide.variables?.id === action.id ? (decide.variables.decision === "approve" ? "approve" : "reject") : null;

  return (
    <ActionCard
      action={toActionView(action, {
        why: opened && detail.isPending ? "Loading the audit trail…" : reasoning,
        tokens: tokensIn + tokensOut > 0 ? { tokensIn, tokensOut } : null,
      })}
      onToggle={(o) => o && setOpened(true)}
      canDecide={isOwner || status !== "authenticated"}
      busy={busy}
      onApprove={(id) => decide.mutate({ id: Number(id), decision: "approve" })}
      onReject={(id, comment) => decide.mutate({ id: Number(id), decision: "reject", comment })}
    />
  );
}

/**
 * Actions awaiting approval, highest value first. The full list keeps its order while it
 * is open: new actions join at the end, so a card never moves under the pointer just as
 * someone presses Approve.
 */
export function PendingActionList({ limit }: { limit?: number }) {
  const q = useActions("pending_approval");
  const [order, setOrder] = useState<number[]>([]);
  if (q.data && limit === undefined) {
    const known = new Set(order);
    const added = q.data.filter((a) => !known.has(a.id)).sort((a, b) => b.value - a.value);
    if (added.length) setOrder([...order, ...added.map((a) => a.id)]);
  }
  if (q.isPending) return <LoadingRows rows={3} />;
  if (q.isError) return <ErrorState compact error={q.error} onRetry={() => void q.refetch()} />;
  const place = new Map(order.map((id, i) => [id, i]));
  const items = [...q.data]
    .sort((a, b) => (limit === undefined ? (place.get(a.id) ?? 0) - (place.get(b.id) ?? 0) : b.value - a.value))
    .slice(0, limit);
  if (items.length === 0)
    return (
      <EmptyState compact icon={CheckCheck} title="Nothing waiting for you">
        Every proposed action is decided or within policy.
      </EmptyState>
    );
  return (
    <div className="space-y-3">
      {items.map((a) => (
        <ConnectedActionCard key={a.id} action={a} />
      ))}
    </div>
  );
}
