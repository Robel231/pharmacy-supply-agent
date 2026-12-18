/** Map API models to the view models the shared components take. */
import type { EmailMessageView } from "@/components/email-thread";
import type { TimelineEvent } from "@/components/event-timeline";
import { PO_STATUS, statusMeta } from "@/lib/status";
import type { MailOut, OrderDetail } from "./types";

const EVENT_TITLE: Record<string, string> = {
  created: "Drafted",
  approved: "Approved",
  sent: "Sent to supplier",
  confirmation: "Supplier confirmed",
  follow_up: "Follow-up sent",
  no_reply_timeout: "No reply: cancelled",
  late: "Flagged late",
  shipped: "Shipped",
  received: "Received",
  invoiced: "Invoiced",
  matched: "Matched",
  closed: "Closed",
  cancelled: "Cancelled",
  declined: "Declined by supplier",
  replan: "Missing lines re-planned",
};

function payloadText(payload: Record<string, unknown>): string | undefined {
  const parts = Object.entries(payload)
    .filter(([, v]) => v !== null && v !== "" && (typeof v === "string" || typeof v === "number" || typeof v === "boolean"))
    .map(([k, v]) => `${k.replace(/_/g, " ")}: ${String(v)}`);
  return parts.length ? parts.join(" · ") : undefined;
}

export function orderTimeline(order: OrderDetail): TimelineEvent[] {
  return order.events.map((e) => {
    const to = statusMeta(PO_STATUS, e.to_status);
    const actor: TimelineEvent["actor"] =
      e.event_type === "confirmation" || e.event_type === "declined"
        ? "supplier"
        : e.event_type.includes("timeout") || e.event_type === "late" || e.event_type === "follow_up"
          ? "timer"
          : e.event_type === "approved"
            ? "user"
            : "agent";
    return {
      id: e.id,
      at: e.created_at,
      title: EVENT_TITLE[e.event_type] ?? e.event_type.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()),
      description: [e.from_status && e.from_status !== e.to_status ? `${statusMeta(PO_STATUS, e.from_status).label} → ${to.label}` : null, payloadText(e.payload)]
        .filter(Boolean)
        .join(" · ") || undefined,
      tone: to.tone,
      actor,
      actorName: actor === "supplier" ? order.supplier : undefined,
    };
  });
}

const INJECTION_KEYS = ["injection", "instructions", "suspicious", "ignored_instructions"];

export function emailView(m: MailOut): EmailMessageView {
  const parsed = m.parsed ?? {};
  const extracted = Object.entries(parsed)
    .filter(([k, v]) => !INJECTION_KEYS.some((i) => k.includes(i)) && v !== null && v !== "" && typeof v !== "object")
    .slice(0, 9)
    .map(([k, v]) => ({ label: k.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()), value: String(v) }));
  const flagged = Object.entries(parsed).some(([k, v]) => INJECTION_KEYS.some((i) => k.includes(i)) && Boolean(v) && !(Array.isArray(v) && v.length === 0));
  return {
    id: m.id,
    direction: m.direction,
    from: m.from_addr,
    to: m.to_addr,
    subject: m.subject,
    sentAt: m.created_at,
    body: m.body,
    extracted,
    injectionFlagged: flagged,
  };
}
