"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, type ReactNode } from "react";
import { ApiError, UNAUTHORIZED_EVENT } from "@/lib/api/client";
import { authApi, type SessionUser } from "./contract";

/**
 * - `authenticated`: a valid session cookie; `user` is set.
 * - `anonymous`: the backend answered 401; the app shell redirects to /login.
 * - `auth-unavailable`: the backend runs but has no auth routes yet (404). The shell
 *   renders with a banner saying so, instead of locking everyone out.
 * - `unreachable`: the backend did not answer. The shell renders with a banner.
 */
export type SessionStatus = "loading" | "authenticated" | "anonymous" | "auth-unavailable" | "unreachable";

interface SessionValue {
  status: SessionStatus;
  user: SessionUser | null;
  isOwner: boolean;
  signOut: () => Promise<void>;
  refresh: () => Promise<unknown>;
}

const SessionContext = createContext<SessionValue | null>(null);
export const SESSION_KEY = ["session"] as const;

export function SessionProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const router = useRouter();
  const query = useQuery({
    queryKey: SESSION_KEY,
    queryFn: authApi.me,
    retry: false,
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: true,
  });

  let status: SessionStatus = "loading";
  if (query.data) status = "authenticated";
  else if (query.error instanceof ApiError) {
    if (query.error.status === 401 || query.error.status === 403) status = "anonymous";
    else if (query.error.status === 404 || query.error.status === 405) status = "auth-unavailable";
    else status = "unreachable";
  } else if (query.error) status = "unreachable";

  useEffect(() => {
    const onUnauthorized = () => {
      qc.setQueryData(SESSION_KEY, null);
      void qc.invalidateQueries({ queryKey: SESSION_KEY });
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, [qc]);

  const signOut = useCallback(async () => {
    try {
      await authApi.logout();
    } catch {
      // the cookie may already be gone; sign out locally either way
    }
    qc.clear();
    router.replace("/login");
  }, [qc, router]);

  const value = useMemo<SessionValue>(
    () => ({
      status,
      user: query.data ?? null,
      isOwner: query.data?.role === "owner",
      signOut,
      refresh: query.refetch,
    }),
    [status, query.data, query.refetch, signOut],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionValue {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error("useSession must be used inside <SessionProvider>");
  return ctx;
}

/** Send anonymous visitors to /login, keeping where they were going. */
export function useRequireSession(): SessionValue {
  const session = useSession();
  const router = useRouter();
  const pathname = usePathname();
  useEffect(() => {
    if (session.status === "anonymous") {
      const next = pathname && pathname !== "/" ? `?next=${encodeURIComponent(pathname)}` : "";
      router.replace(`/login${next}`);
    }
  }, [session.status, router, pathname]);
  return session;
}
