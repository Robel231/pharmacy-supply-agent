"use client";

import { useSearchParams } from "next/navigation";
import { useCallback } from "react";
import type { AbcClass } from "@/lib/api/inventory";
import { STOCK_STATUS, type StockStatus } from "@/lib/status";

export interface ListParams {
  q: string;
  abc: AbcClass | null;
  status: StockStatus | null;
  page: number;
}

const ABC: readonly string[] = ["A", "B", "C"];

let lastSearch = "";

/** Keep the filters when a product opens, so "Inventory" on its page returns to the same list. */
export function rememberListSearch() {
  lastSearch = window.location.search;
}

export const lastListSearch = () => lastSearch;

/** The list's filters live in the URL, so back, reload and shared links keep them. */
export function useListParams(): [ListParams, (patch: Partial<ListParams>) => void] {
  const sp = useSearchParams();
  const abc = sp.get("abc");
  const status = sp.get("status");
  const page = Number(sp.get("page"));

  const update = useCallback((patch: Partial<ListParams>) => {
    const next = new URLSearchParams(window.location.search);
    // any change of filter starts again from the first page
    for (const [key, value] of Object.entries({ page: null, ...patch })) {
      if (value === null || value === "" || (key === "page" && value === 1)) next.delete(key);
      else next.set(key, String(value));
    }
    const search = next.toString();
    window.history.replaceState(null, "", search ? `/inventory?${search}` : "/inventory");
  }, []);

  return [
    {
      q: sp.get("q") ?? "",
      abc: abc && ABC.includes(abc) ? (abc as AbcClass) : null,
      status: status && status in STOCK_STATUS ? (status as StockStatus) : null,
      page: Number.isInteger(page) && page > 0 ? page : 1,
    },
    update,
  ];
}
