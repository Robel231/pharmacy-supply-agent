/**
 * The auth HTTP contract the web app expects. The backend has the logic
 * (backend/app/services/auth.py: `authenticate`, `issue_session`, `read_session`, and
 * the signed httpOnly cookie in app/security.py) but no routes yet, so these endpoints
 * are not in the generated schema. When they land, regenerate the types
 * (`npm run gen:api`) and switch `session.tsx` to the generated client; the shapes
 * below mirror `AuthUser` and should match one to one.
 *
 *   POST /api/v1/auth/login   {email, password} → 200 SessionUser + Set-Cookie (401 on bad credentials)
 *   POST /api/v1/auth/logout  → 204, clears the cookie
 *   GET  /api/v1/auth/me      → 200 SessionUser, 401 without a valid session
 */
import { ApiError, UNAUTHORIZED_EVENT } from "@/lib/api/client";

export const AUTH_PATHS = {
  login: "/api/v1/auth/login",
  logout: "/api/v1/auth/logout",
  me: "/api/v1/auth/me",
} as const;

export type Role = "owner" | "branch_staff";

/** Mirrors `AuthUser` in backend/app/services/auth.py. */
export interface SessionUser {
  user_id: number;
  tenant_id: string;
  role: Role;
  branch_id: number | null;
  full_name: string;
  email: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      credentials: "include",
      ...init,
      headers: { Accept: "application/json", ...(init.body ? { "Content-Type": "application/json" } : {}) },
    });
  } catch (err) {
    throw new ApiError(0, err instanceof Error ? err.message : "Network error");
  }
  if (res.status === 401 && path !== AUTH_PATHS.login) {
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  }
  if (!res.ok) {
    let detail: unknown;
    try {
      detail = ((await res.json()) as { detail?: unknown }).detail;
    } catch {
      detail = undefined;
    }
    throw new ApiError(res.status, typeof detail === "string" ? detail : `${res.status}`, detail);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const authApi = {
  me: () => call<SessionUser>(AUTH_PATHS.me),
  login: (body: LoginRequest) =>
    call<SessionUser>(AUTH_PATHS.login, { method: "POST", body: JSON.stringify(body) }),
  logout: () => call<void>(AUTH_PATHS.logout, { method: "POST" }),
};
