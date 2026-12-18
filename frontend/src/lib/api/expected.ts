/**
 * What each screen needs from the API, so an unwired section can say exactly what it
 * is waiting for. The operation strings are the web app's expectation; the backend's
 * schema decides the final names, and `hasOperation` checks against it.
 */
export interface Capability {
  /** Plain-language name of the backend feature. */
  label: string;
  /** Expected operations, `METHOD /path`. */
  operations: string[];
}

export const CAPABILITIES = {
  auth: {
    label: "Sign-in",
    operations: ["POST /api/v1/auth/login", "POST /api/v1/auth/logout", "GET /api/v1/auth/me"],
  },
  branches: { label: "Branch list", operations: ["GET /api/v1/branches"] },
  dashboard: {
    label: "Dashboard summary (risk by branch, cash plan, ROI)",
    operations: ["GET /api/v1/dashboard"],
  },
  alerts: { label: "Alerts", operations: ["GET /api/v1/alerts"] },
  actions: {
    label: "Actions and approvals",
    operations: [
      "GET /api/v1/actions",
      "POST /api/v1/actions/{action_id}/approve",
      "POST /api/v1/actions/{action_id}/reject",
    ],
  },
  plan: {
    label: "Buying plan",
    operations: ["GET /api/v1/plans/latest", "POST /api/v1/plans"],
  },
  curve: { label: "Marginal value curve", operations: ["GET /api/v1/plans/{plan_id}/curve"] },
  transfers: { label: "Transfer orders", operations: ["GET /api/v1/transfers"] },
  orders: {
    label: "Purchase orders",
    operations: ["GET /api/v1/orders", "GET /api/v1/orders/{order_id}"],
  },
  orderMail: { label: "Order email threads", operations: ["GET /api/v1/orders/{order_id}/messages"] },
  suppliers: {
    label: "Suppliers and scorecards",
    operations: ["GET /api/v1/suppliers", "GET /api/v1/suppliers/{supplier_id}"],
  },
  quotes: { label: "Quotes and RFQs", operations: ["GET /api/v1/rfqs", "GET /api/v1/quotes"] },
  receiving: {
    label: "Receiving (invoice upload, extraction, three-way match)",
    operations: [
      "POST /api/v1/receiving/invoices",
      "GET /api/v1/receiving/invoices/{invoice_id}",
      "POST /api/v1/receiving/invoices/{invoice_id}/confirm",
    ],
  },
  inventory: {
    label: "Products and batches",
    operations: ["GET /api/v1/products", "GET /api/v1/batches"],
  },
  forecast: {
    label: "Demand forecast",
    operations: ["GET /api/v1/forecast"],
  },
  expiry: { label: "Expiry risk", operations: ["GET /api/v1/expiry"] },
  recalls: { label: "Recalls", operations: ["GET /api/v1/recalls"] },
  backtest: {
    label: "Backtest",
    operations: ["GET /api/v1/backtest/latest", "POST /api/v1/backtest/run"],
  },
  chat: { label: "Agent chat (streamed)", operations: ["POST /api/v1/chat"] },
  audit: { label: "Audit log", operations: ["GET /api/v1/audit"] },
  settings: {
    label: "Tenant settings",
    operations: ["GET /api/v1/settings", "PUT /api/v1/settings"],
  },
} as const satisfies Record<string, Capability>;

export type CapabilityKey = keyof typeof CAPABILITIES;
