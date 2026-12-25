"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { useOrders, useRfqs } from "./queries";

/**
 * Mount on a page that shows approvals or orders. Requests for quotes and orders poll at
 * their own pace (see pace.ts); when a supplier's answer changes one of them, what
 * depends on it (approvals, briefings, open order details) is fetched again.
 */
export function useLiveUpdates(): void {
  const qc = useQueryClient();
  const rfqs = useRfqs().data;
  const orders = useOrders().data;
  const last = useRef({ rfqs, orders });
  useEffect(() => {
    const before = last.current;
    last.current = { rfqs, orders };
    const changed = (before.rfqs && before.rfqs !== rfqs) || (before.orders && before.orders !== orders);
    if (!changed) return;
    void qc.invalidateQueries({ queryKey: ["actions"] });
    void qc.invalidateQueries({ queryKey: ["briefings"] });
  }, [qc, rfqs, orders]);
}
