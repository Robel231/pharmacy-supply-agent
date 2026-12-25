/** Map API models to the view models the shared components take. */
import type { EmailMessageView } from "@/components/email-thread";
import type { TimelineEvent } from "@/components/event-timeline";
import { PO_STATUS, statusMeta } from "@/lib/status";
import type { MailOut, OrderDetail } from "./types";

/** Event names as the order state machine writes them (backend/app/core/order_fsm.py). */
const EVENT_TITLE: Record<string, string> = {
  created: "Drafted",
  approve: "Approved",
  send: "Sent to supplier",
  confirm: "Supplier confirmed",
  decline: "Declined by supplier",
  ship: "Shipped",
  receive: "Received",
  invoice: "Invoiced",
  match: "Matched",
  close: "Closed",
  cancel: "Cancelled",
  follow_up: "Follow-up sent",
  no_reply_timeout: "No reply: cancelled",
  late: "Flagged late",
};
const FROM_SUPPLIER = ["confirm", "decline", "ship"];
const FROM_TIMER = ["follow_up", "no_reply_timeout", "late"];

function payloadText(payload: Record<string, unknown>): string | undefined {
  const parts = Object.entries(payload)
    .filter(([, v]) => v !== null && v !== "" && (typeof v === "string" || typeof v === "number" || typeof v === "boolean"))
    .map(([k, v]) => `${k.replace(/_/g, " ")}: ${String(v)}`);
  return parts.length ? parts.join(" · ") : undefined;
}

export function orderTimeline(order: OrderDetail): TimelineEvent[] {
  return order.events.map((e) => {
    const to = statusMeta(PO_STATUS, e.to_status);
    const actor: TimelineEvent["actor"] = FROM_SUPPLIER.includes(e.event_type)
      ? "supplier"
      : FROM_TIMER.includes(e.event_type)
        ? "timer"
        : e.actor.startsWith("user:")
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

/** The parser is told to say in `notes` when an email tries to give it instructions. */
const INJECTION_NOTE = /\b(instruct\w*|assistant|ignore\w*|not followed|prompt)\b/i;

export function emailView(m: MailOut): EmailMessageView {
  const parsed = m.parsed ?? {};
  const extracted = Object.entries(parsed)
    .filter(([, v]) => v !== null && v !== "" && typeof v !== "object")
    .slice(0, 9)
    .map(([k, v]) => ({ label: k.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()), value: String(v) }));
  const lines = parsed.lines;
  if (Array.isArray(lines) && lines.length) extracted.push({ label: "Lines", value: String(lines.length) });
  const flagged = m.direction === "inbound" && typeof parsed.notes === "string" && INJECTION_NOTE.test(parsed.notes);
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
