"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import type { StockStatus } from "@/lib/status";
import { api, ApiError, unwrap } from "./client";

export type AbcClass = "A" | "B" | "C";

export interface InventoryQuery {
  branch: number | "all";
  q: string;
  abc: AbcClass | null;
  status: StockStatus | null;
  /** 1-based. */
  page: number;
}

export const INVENTORY_PAGE_SIZE = 50;

/** One page of stock lines, riskiest first. The last page stays up while the next loads. */
export function useInventory({ branch, q, abc, status, page }: InventoryQuery) {
  return useQuery({
    queryKey: ["inventory", "list", branch, q, abc, status, page] as const,
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/inventory", {
          params: {
            query: {
              branch_id: branch === "all" ? undefined : branch,
              q: q || undefined,
              abc: abc ?? undefined,
              status: status ?? undefined,
              limit: INVENTORY_PAGE_SIZE,
              offset: (page - 1) * INVENTORY_PAGE_SIZE,
            },
          },
          signal,
        }),
      ),
    placeholderData: keepPreviousData,
  });
}

/** One product at one branch: batches, orders, transfers, forecast and plan decision. */
export function useInventoryDetail(productId: number, branchId: number) {
  return useQuery({
    queryKey: ["inventory", "detail", productId, branchId] as const,
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/inventory/{product_id}/{branch_id}", {
          params: { path: { product_id: productId, branch_id: branchId } },
          signal,
        }),
      ),
    // a product or branch that is not there will not appear on a retry
    retry: (count, err) => !(err instanceof ApiError && err.status < 500 && err.status > 0) && count < 2,
  });
}
