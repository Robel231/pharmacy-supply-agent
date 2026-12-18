"use client";

import { useSyncExternalStore } from "react";
import { formatDateTime, formatRelative } from "@/lib/format";

// re-render once a minute so "2 minutes ago" stays true
function subscribe(cb: () => void) {
  const t = setInterval(cb, 60_000);
  return () => clearInterval(t);
}

/**
 * "3 hours ago", with the exact Addis time on hover. The relative text depends on the
 * clock, so it is computed on the client only; the prerendered shell shows the
 * absolute time instead.
 */
export function RelativeTime({ value, className }: { value: string; className?: string }) {
  const absolute = formatDateTime(value);
  const relative = useSyncExternalStore(
    subscribe,
    () => formatRelative(value, Math.floor(Date.now() / 60_000) * 60_000),
    () => absolute,
  );
  return (
    <time dateTime={value} title={absolute} className={className}>
      {relative}
    </time>
  );
}
