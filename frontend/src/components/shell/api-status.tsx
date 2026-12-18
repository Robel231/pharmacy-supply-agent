"use client";

import { useQuery } from "@tanstack/react-query";
import { api, unwrap } from "@/lib/api/client";
import { cn } from "@/lib/utils";

/** Polls the backend's `/healthz` (proxied same-origin) for the sidebar status line. */
export function useHealth() {
  return useQuery({
    queryKey: ["healthz"],
    queryFn: () => unwrap(api.GET("/healthz")),
    refetchInterval: 30_000,
    retry: false,
  });
}

export function ApiStatus({ className }: { className?: string }) {
  const { data, isPending, isError } = useHealth();
  const state = isPending
    ? { dot: "bg-neutral", text: "Checking API…" }
    : isError
      ? { dot: "bg-critical", text: "API unreachable" }
      : data?.status === "ok"
        ? { dot: "bg-success", text: "API and database online" }
        : { dot: "bg-warning", text: "API up, database unreachable" };
  return (
    <div className={cn("flex items-center gap-2 text-[11px] text-muted-foreground", className)} role="status">
      <span className="relative flex size-2">
        {!isPending && !isError && data?.status === "ok" && (
          <span className="absolute inline-flex size-full animate-ping rounded-full bg-success opacity-30 motion-reduce:hidden" />
        )}
        <span className={cn("relative inline-flex size-2 rounded-full", state.dot)} />
      </span>
      {state.text}
    </div>
  );
}
