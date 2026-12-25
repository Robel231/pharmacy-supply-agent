/**
 * The status vocabulary, mirrored from backend/app/models/enums.py. Each value maps to
 * a label and a tone; tones are reserved meanings (see globals.css) and a badge always
 * shows an icon with the label, so colour never carries the meaning alone.
 */

export type Tone =
  | "critical" // stockout risk, failed, forbidden
  | "serious" // quarantine, recall hit, late
  | "warning" // expiry, partial, needs attention
  | "pending" // awaiting approval or a decision
  | "info" // in flight: sent, shipped, running
  | "success" // done: received, matched, executed
  | "neutral"; // draft, closed, cancelled, inactive

export interface StatusMeta {
  label: string;
  tone: Tone;
}

type Vocabulary<K extends string> = Record<K, StatusMeta>;

export const PO_STATUS = {
  draft: { label: "Draft", tone: "neutral" },
  approved: { label: "Approved", tone: "pending" },
  sent: { label: "Sent", tone: "info" },
  confirmed: { label: "Confirmed", tone: "info" },
  partly_confirmed: { label: "Partly confirmed", tone: "warning" },
  shipped: { label: "Shipped", tone: "info" },
  received: { label: "Received", tone: "success" },
  invoiced: { label: "Invoiced", tone: "success" },
  matched: { label: "Matched", tone: "success" },
  closed: { label: "Closed", tone: "neutral" },
  cancelled: { label: "Cancelled", tone: "neutral" },
} as const satisfies Vocabulary<string>;
export type POStatus = keyof typeof PO_STATUS;

/** Board columns for the orders page, in lifecycle order. */
export const PO_BOARD: { key: string; label: string; statuses: POStatus[] }[] = [
  { key: "draft", label: "Draft", statuses: ["draft", "approved"] },
  { key: "sent", label: "Awaiting supplier", statuses: ["sent"] },
  { key: "confirmed", label: "Confirmed", statuses: ["confirmed", "partly_confirmed"] },
  { key: "shipped", label: "In transit", statuses: ["shipped"] },
  { key: "received", label: "Received", statuses: ["received", "invoiced"] },
  { key: "done", label: "Matched & closed", statuses: ["matched", "closed"] },
];

export const ACTION_STATUS = {
  proposed: { label: "Proposed", tone: "neutral" },
  pending_approval: { label: "Awaiting approval", tone: "pending" },
  approved: { label: "Approved", tone: "info" },
  rejected: { label: "Rejected", tone: "neutral" },
  withdrawn: { label: "Withdrawn", tone: "neutral" },
  forbidden: { label: "Forbidden", tone: "critical" },
  executed: { label: "Done", tone: "success" },
  failed: { label: "Failed", tone: "critical" },
} as const satisfies Vocabulary<string>;
export type ActionStatus = keyof typeof ACTION_STATUS;

export const ACTION_KIND = {
  send_po: { label: "Send purchase order", tone: "info" },
  send_rfq: { label: "Request quotes", tone: "info" },
  counter_offer: { label: "Counter-offer", tone: "info" },
  transfer: { label: "Branch transfer", tone: "info" },
  quarantine: { label: "Quarantine lot", tone: "serious" },
  claim_email: { label: "Supplier claim", tone: "warning" },
  write_off: { label: "Write off", tone: "warning" },
  return_to_supplier: { label: "Return to supplier", tone: "warning" },
  follow_up: { label: "Follow up", tone: "info" },
} as const satisfies Vocabulary<string>;
export type ActionKind = keyof typeof ACTION_KIND;

export const POLICY_DECISION = {
  auto: { label: "Runs automatically", tone: "success" },
  needs_approval: { label: "Needs approval", tone: "pending" },
  forbidden: { label: "Forbidden by policy", tone: "critical" },
} as const satisfies Vocabulary<string>;
export type PolicyDecision = keyof typeof POLICY_DECISION;

export const BATCH_STATUS = {
  available: { label: "Available", tone: "success" },
  quarantined: { label: "Quarantined", tone: "serious" },
  returned: { label: "Returned", tone: "neutral" },
  written_off: { label: "Written off", tone: "neutral" },
  depleted: { label: "Depleted", tone: "neutral" },
} as const satisfies Vocabulary<string>;
export type BatchStatus = keyof typeof BATCH_STATUS;

export const TRANSFER_STATUS = {
  proposed: { label: "Proposed", tone: "pending" },
  approved: { label: "To pack", tone: "info" },
  in_transit: { label: "In transit", tone: "info" },
  received: { label: "Received", tone: "success" },
  cancelled: { label: "Cancelled", tone: "neutral" },
} as const satisfies Vocabulary<string>;
export type TransferStatus = keyof typeof TRANSFER_STATUS;

export const RFQ_STATUS = {
  draft: { label: "Draft", tone: "neutral" },
  sent: { label: "Awaiting quotes", tone: "info" },
  quoted: { label: "Quoted", tone: "pending" },
  countered: { label: "Countered", tone: "info" },
  awarded: { label: "Awarded", tone: "success" },
  declined: { label: "Declined", tone: "neutral" },
  withdrawn: { label: "Withdrawn", tone: "neutral" },
  expired: { label: "Expired", tone: "neutral" },
} as const satisfies Vocabulary<string>;
export type RFQStatus = keyof typeof RFQ_STATUS;

export const QUOTE_STATUS = {
  received: { label: "Received", tone: "pending" },
  countered: { label: "Countered", tone: "info" },
  accepted: { label: "Accepted", tone: "success" },
  rejected: { label: "Rejected", tone: "neutral" },
  expired: { label: "Expired", tone: "neutral" },
} as const satisfies Vocabulary<string>;
export type QuoteStatus = keyof typeof QUOTE_STATUS;

export const RECALL_MATCH_STATUS = {
  open: { label: "Needs review", tone: "warning" },
  quarantined: { label: "Quarantined", tone: "critical" },
  dismissed: { label: "Dismissed", tone: "neutral" },
  resolved: { label: "Resolved", tone: "success" },
} as const satisfies Vocabulary<string>;
export type RecallMatchStatus = keyof typeof RECALL_MATCH_STATUS;

export const JOB_STATUS = {
  queued: { label: "Queued", tone: "neutral" },
  running: { label: "Running", tone: "info" },
  succeeded: { label: "Succeeded", tone: "success" },
  failed: { label: "Failed, retrying", tone: "warning" },
  dead: { label: "Dead", tone: "critical" },
} as const satisfies Vocabulary<string>;
export type JobStatus = keyof typeof JOB_STATUS;

/** Stock status of a product at a branch (backend/app/core/stock_status.py). */
export const STOCK_STATUS = {
  out: { label: "Out of stock", tone: "critical" },
  below_reorder: { label: "Below reorder point", tone: "warning" },
  ok: { label: "Healthy", tone: "success" },
  overstocked: { label: "Overstocked", tone: "info" },
} as const satisfies Vocabulary<string>;
export type StockStatus = keyof typeof STOCK_STATUS;

/** What the latest morning plan decided for one product at one branch. */
export const PLAN_OUTCOME = {
  buy: { label: "Buying", tone: "info" },
  transfer: { label: "Moving stock", tone: "info" },
  deferred: { label: "Needed, not bought", tone: "warning" },
  none: { label: "No action needed", tone: "neutral" },
} as const satisfies Vocabulary<string>;

/** Expiry urgency from days left; thresholds follow the 30/60/90-day review buckets. */
/** What held a plan line back (the solver's binding constraints), in plain words. */
export const BINDING_LABEL: Record<string, string> = {
  budget: "Held by the weekly budget",
  moq: "Held by the minimum order quantity",
  min_order_value: "Held by the supplier's minimum order value",
  price_break: "Sized to reach a price break",
  pack_size: "Rounded to whole packs",
  shelf_life_cap: "Capped so it sells before expiry",
};

/** Why a need was left unfunded (the optimiser's deferred reasons), in plain words. */
export const DEFERRED_REASON: Record<string, string> = {
  budget: "Not enough budget left",
  not_worth_it: "Not worth it at this budget",
  covered_elsewhere: "Covered by a transfer",
  moq_exceeds_need: "Minimum order is far above the need",
  min_order_value_or_budget: "Below the supplier's minimum order, or over budget",
  min_order_value: "Below the supplier's minimum order value",
  shelf_life_cap: "Would expire before it sells",
  no_offer: "No supplier offers it",
  no_need: "Stock already covers the need",
  no_margin: "Sells at no margin",
};

/** Why stock moves between branches. */
export const TRANSFER_KIND: Record<string, string> = {
  excess: "Surplus at the source",
  expiry_rescue: "Expiry rescue",
  balance: "Balancing stock",
};

/** A code from the backend in plain words: the mapped label, or the code made readable. */
export function plainWords(map: Record<string, string>, code: string): string {
  return map[code] ?? code.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
}

export function expiryMeta(daysLeft: number): StatusMeta {
  if (daysLeft < 0) return { label: "Expired", tone: "critical" };
  if (daysLeft <= 30) return { label: `${daysLeft} d left`, tone: "critical" };
  if (daysLeft <= 60) return { label: `${daysLeft} d left`, tone: "serious" };
  if (daysLeft <= 90) return { label: `${daysLeft} d left`, tone: "warning" };
  return { label: `${daysLeft} d left`, tone: "neutral" };
}

/** Look up any value in a vocabulary, falling back to a neutral, readable label. */
export function statusMeta<V extends Record<string, StatusMeta>>(vocab: V, value: string): StatusMeta {
  return (
    (vocab as Record<string, StatusMeta>)[value] ?? {
      label: value.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()),
      tone: "neutral",
    }
  );
}
