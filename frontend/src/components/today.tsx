"use client";

import { useSyncExternalStore } from "react";
import { TIME_ZONE } from "@/lib/format";

const noop = () => () => {};

/** Today's date in Addis Ababa, rendered on the client only (no hydration mismatch). */
export function Today({ className }: { className?: string }) {
  const text = useSyncExternalStore(
    noop,
    () =>
      new Date().toLocaleDateString("en-GB", {
        timeZone: TIME_ZONE,
        weekday: "long",
        day: "numeric",
        month: "long",
      }),
    () => null,
  );
  return <span className={className}>{text ?? " "}</span>;
}
