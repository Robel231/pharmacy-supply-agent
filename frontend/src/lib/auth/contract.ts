/**
 * Auth over the generated client: the backend sets a signed httpOnly session cookie on
 * login (same-origin through the Next rewrite), `me` reads it, `logout` clears it.
 */
import { api, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { Me } from "@/lib/api/types";

export type Role = Me["role"];
export type SessionUser = Me;
export type LoginRequest = components["schemas"]["LoginIn"];

export const authApi = {
  me: () => unwrap(api.GET("/api/v1/auth/me")),
  login: (body: LoginRequest) => unwrap(api.POST("/api/v1/auth/login", { body })),
  logout: () => unwrap(api.POST("/api/v1/auth/logout")),
};
