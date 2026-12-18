import type { NextConfig } from "next";

/**
 * The browser only ever calls same-origin `/api/*` (and `/healthz`); the Next server
 * forwards them to the FastAPI backend. That keeps the session cookie first-party
 * (httpOnly, SameSite=Lax) on Vercel with the backend on another host, and needs
 * no CORS. `API_BASE_URL` is read when the config loads: at `next dev` start-up
 * locally and at build time on Vercel.
 */
const apiBase = (process.env.API_BASE_URL ?? "http://localhost:8077").replace(/\/$/, "");

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  poweredByHeader: false,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async rewrites() {
    return [
      { source: "/healthz", destination: `${apiBase}/healthz` },
      { source: "/api/:path*", destination: `${apiBase}/api/:path*` },
    ];
  },
};

export default nextConfig;
