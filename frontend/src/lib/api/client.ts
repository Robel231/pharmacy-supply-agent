import createClient, { type Middleware } from "openapi-fetch";
import { API_OPERATIONS } from "./paths.generated";
import type { paths } from "./schema";

/**
 * The one HTTP client. Types come from the backend's OpenAPI schema
 * (`npm run gen:api`); the base URL is same-origin and the Next server forwards
 * `/api/*` to the backend, so the session cookie stays first-party.
 */
export const UNAUTHORIZED_EVENT = "psa:unauthorized";

const authMiddleware: Middleware = {
  onResponse({ request, response }) {
    // auth routes answer 401 as part of their contract; the session query handles those
    const authRoute = new URL(request.url, "http://x").pathname.startsWith("/api/v1/auth/");
    if (response.status === 401 && !authRoute && typeof window !== "undefined") {
      window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
    }
    return response;
  },
};

export const api = createClient<paths>({ baseUrl: "", credentials: "include" });
api.use(authMiddleware);

/** An HTTP failure with the backend's `detail`, when it sent one. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly detail?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }

  get isUnreachable(): boolean {
    // the Next rewrite answers 500/502/503/504 when the backend is down
    return this.status === 0 || this.status >= 500;
  }
}

function detailMessage(detail: unknown): string | undefined {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const first = detail[0] as { msg?: unknown } | undefined;
    if (first && typeof first.msg === "string") return first.msg;
  }
  return undefined;
}

/**
 * Turn an openapi-fetch result into data or a thrown ApiError, for TanStack Query:
 * `queryFn: () => unwrap(api.GET("/api/v1/..."))`.
 */
export async function unwrap<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  let result: { data?: T; error?: unknown; response: Response };
  try {
    result = await call;
  } catch (err) {
    throw new ApiError(0, err instanceof Error ? err.message : "Network error");
  }
  const { data, error, response } = result;
  if (response.ok) return data as T;
  const detail = (error as { detail?: unknown } | undefined)?.detail ?? error;
  throw new ApiError(
    response.status,
    detailMessage(detail) ?? `${response.status} ${response.statusText || "error"}`,
    detail,
  );
}

/** Whether the backend's schema (as last generated) has this operation, e.g. `"GET /api/v1/orders"`. */
export function hasOperation(op: string): boolean {
  return (API_OPERATIONS as readonly string[]).includes(op);
}
