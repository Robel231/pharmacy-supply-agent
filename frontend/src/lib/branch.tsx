"use client";

import { createContext, useCallback, useContext, useMemo, useSyncExternalStore, type ReactNode } from "react";
import { useSession } from "@/lib/auth/session";

/**
 * The branch filter in the top bar. Owners choose a branch or "all"; branch staff are
 * fixed to their own branch (the API scopes them anyway). The choice is kept per
 * browser. Branch names come from the API (`GET /api/v1/branches`); until that exists
 * the switcher offers "All branches" only and says why.
 */
export interface Branch {
  id: number;
  name: string;
}

export type BranchScope = number | "all";

interface BranchValue {
  branches: Branch[];
  scope: BranchScope;
  setScope: (s: BranchScope) => void;
  locked: boolean;
  current: Branch | null;
}

const KEY = "psa-branch";
const listeners = new Set<() => void>();
const BranchContext = createContext<BranchValue | null>(null);

function subscribe(cb: () => void) {
  listeners.add(cb);
  window.addEventListener("storage", cb);
  return () => {
    listeners.delete(cb);
    window.removeEventListener("storage", cb);
  };
}

function readScope(): string {
  try {
    return localStorage.getItem(KEY) ?? "all";
  } catch {
    return "all";
  }
}

export function BranchProvider({ branches, children }: { branches: Branch[]; children: ReactNode }) {
  const { user } = useSession();
  const raw = useSyncExternalStore(subscribe, readScope, () => "all");
  const locked = user?.role === "branch_staff" && user.branch_id != null;

  let scope: BranchScope = "all";
  if (locked) scope = user.branch_id as number;
  else if (raw !== "all" && branches.some((b) => String(b.id) === raw)) scope = Number(raw);

  const setScope = useCallback((s: BranchScope) => {
    try {
      localStorage.setItem(KEY, String(s));
    } catch {
      // ignore
    }
    listeners.forEach((l) => l());
  }, []);

  const value = useMemo<BranchValue>(
    () => ({
      branches,
      scope,
      setScope,
      locked,
      current: scope === "all" ? null : (branches.find((b) => b.id === scope) ?? null),
    }),
    [branches, scope, setScope, locked],
  );
  return <BranchContext.Provider value={value}>{children}</BranchContext.Provider>;
}

export function useBranch(): BranchValue {
  const ctx = useContext(BranchContext);
  if (!ctx) throw new Error("useBranch must be used inside <BranchProvider>");
  return ctx;
}
