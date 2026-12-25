"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, ApiError, unwrap } from "./client";
import { orderWaiting, pace, rfqWaiting } from "./pace";
import type { components } from "./schema";

/** Query keys in one place, so mutations invalidate exactly what they change. */
export const qk = {
  planLatest: ["plan", "latest"] as const,
  briefings: ["briefings", "today"] as const,
  actions: (status?: string) => ["actions", status ?? "all"] as const,
  action: (id: number) => ["actions", "detail", id] as const,
  orders: ["orders"] as const,
  order: (id: number) => ["orders", id] as const,
  suppliers: ["suppliers"] as const,
  rfqs: ["rfqs"] as const,
  audit: ["audit"] as const,
  settings: ["settings"] as const,
};

type ActionStatus = components["schemas"]["ActionStatus"];

export function usePlanLatest(enabled = true) {
  return useQuery({
    queryKey: qk.planLatest,
    queryFn: () => unwrap(api.GET("/api/v1/plan/latest")),
    retry: false,
    enabled,
  });
}

/** Branches as the latest plan names them (the API has no branch list endpoint). */
export function useBranchesFromPlan(enabled = true): { id: number; name: string }[] {
  const plan = usePlanLatest(enabled);
  const seen = new Map<number, string>();
  for (const l of plan.data?.lines ?? []) seen.set(l.branch_id, l.branch);
  for (const d of plan.data?.deferred ?? []) seen.set(d.branch_id, d.branch);
  for (const t of plan.data?.transfers ?? []) {
    seen.set(t.from_branch_id, t.from_branch);
    seen.set(t.to_branch_id, t.to_branch);
  }
  return [...seen].map(([id, name]) => ({ id, name })).sort((a, b) => a.name.localeCompare(b.name));
}

/** 404 from /plan/latest means no plan has run yet today: a state, not an error. */
export function isNotFound(err: unknown): boolean {
  return err instanceof ApiError && err.status === 404;
}

export function useBriefings() {
  return useQuery({ queryKey: qk.briefings, queryFn: () => unwrap(api.GET("/api/v1/briefings/today")), retry: false });
}

export function useActions(status?: ActionStatus) {
  return useQuery({
    queryKey: qk.actions(status),
    queryFn: () => unwrap(api.GET("/api/v1/actions", { params: { query: { status, limit: 200 } } })),
    refetchInterval: 30_000, // sooner when a supplier's answer arrives: see useLiveUpdates
  });
}

export function useActionDetail(id: number, enabled = true) {
  return useQuery({
    queryKey: qk.action(id),
    queryFn: () => unwrap(api.GET("/api/v1/actions/{action_id}", { params: { path: { action_id: id } } })),
    enabled,
    staleTime: 5 * 60_000,
  });
}

/** Approve or reject an action; refreshes everything an executed action can change. */
export function useDecideAction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, decision, comment }: { id: number; decision: "approve" | "reject"; comment?: string }) => {
      const opts = { params: { path: { action_id: id } }, body: { comment: comment ?? "" } };
      return decision === "approve"
        ? unwrap(api.POST("/api/v1/actions/{action_id}/approve", opts))
        : unwrap(api.POST("/api/v1/actions/{action_id}/reject", opts));
    },
    onSuccess: (action, { decision }) => {
      if (decision === "approve") {
        if (action.status === "failed") toast.error(`Approved, but it failed: ${action.error ?? "unknown error"}`);
        else toast.success(action.status === "executed" ? "Approved and done" : "Approved");
      } else toast.message("Rejected");
      for (const key of [["actions"], ["orders"], ["plan"], ["audit"], ["rfqs"], ["briefings"]]) {
        void qc.invalidateQueries({ queryKey: key });
      }
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "The decision did not go through"),
  });
}

export function useOrders() {
  return useQuery({
    queryKey: qk.orders,
    queryFn: () => unwrap(api.GET("/api/v1/orders", { params: { query: { limit: 500 } } })),
    refetchInterval: (q) => pace(q.state.data, (orders) => orders.some(orderWaiting)),
  });
}

export function useOrder(id: number) {
  return useQuery({
    queryKey: qk.order(id),
    queryFn: () => unwrap(api.GET("/api/v1/orders/{po_id}", { params: { path: { po_id: id } } })),
    enabled: Number.isFinite(id),
    refetchInterval: (q) => pace(q.state.data, orderWaiting),
  });
}

export function useSuppliers() {
  return useQuery({ queryKey: qk.suppliers, queryFn: () => unwrap(api.GET("/api/v1/suppliers")) });
}

export function useRfqs() {
  return useQuery({
    queryKey: qk.rfqs,
    queryFn: () => unwrap(api.GET("/api/v1/rfqs", { params: { query: { limit: 200 } } })),
    refetchInterval: (q) => pace(q.state.data, (rfqs) => rfqs.some(rfqWaiting)),
  });
}

export function useAudit() {
  return useQuery({
    queryKey: qk.audit,
    queryFn: () => unwrap(api.GET("/api/v1/audit", { params: { query: { limit: 500 } } })),
  });
}

export interface BacktestParams {
  /** One service level for every class; null uses the tenant's per-class levels. */
  serviceLevel: number | null;
  /** Weekly budget, santim; null uses the habit baseline's cash. */
  weeklyBudget: number | null;
  /** Whether the agent may move stock between branches; it may by default. */
  transfers?: boolean;
}

/** Agent vs habit baseline over the last 90 days. The first call takes ~20 s (forecasts are prepared, then cached). */
export function useBacktest({ serviceLevel, weeklyBudget, transfers = true }: BacktestParams) {
  return useQuery({
    queryKey: ["backtest", serviceLevel, weeklyBudget, transfers] as const,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/backtest", {
          params: {
            query: {
              ...(serviceLevel != null ? { service_level: serviceLevel } : {}),
              ...(weeklyBudget != null ? { weekly_budget: weeklyBudget } : {}),
              transfers,
            },
          },
        }),
      ),
    staleTime: Infinity,
    placeholderData: keepPreviousData,
  });
}

export function useRecalls() {
  return useQuery({
    queryKey: ["recalls"] as const,
    queryFn: () => unwrap(api.GET("/api/v1/recalls", { params: { query: { limit: 200 } } })),
  });
}

/** Transfer orders as the backend groups them: one per route, small lines dropped. */
export function useTransferOrders() {
  return useQuery({
    queryKey: ["transfer-orders"] as const,
    queryFn: () => unwrap(api.GET("/api/v1/transfer-orders")),
  });
}

/** Matched batches per branch, for one recall or (without an id) all of them. */
export function useRecallHits(recallId?: number) {
  return useQuery({
    queryKey: ["recalls", "hits", recallId ?? "all"] as const,
    queryFn: () =>
      unwrap(api.GET("/api/v1/recalls/hits", { params: { query: recallId != null ? { recall_id: recallId } : {} } })),
  });
}

export function useExpiryRisk(horizonDays = 365) {
  return useQuery({
    queryKey: ["expiry", horizonDays] as const,
    queryFn: () => unwrap(api.GET("/api/v1/expiry/risk", { params: { query: { horizon_days: horizonDays } } })),
  });
}

export function useSettings() {
  return useQuery({ queryKey: qk.settings, queryFn: () => unwrap(api.GET("/api/v1/settings")) });
}
