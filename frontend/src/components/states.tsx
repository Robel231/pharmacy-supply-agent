"use client";

import { CloudOff, type LucideIcon, PlugZap, RotateCw, SearchX, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, hasOperation } from "@/lib/api/client";
import { CAPABILITIES, type CapabilityKey } from "@/lib/api/expected";
import { cn } from "@/lib/utils";

interface StateFrameProps {
  icon: LucideIcon;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  compact?: boolean;
  tone?: "muted" | "critical";
  className?: string;
}

function StateFrame({ icon: Icon, title, children, action, compact, tone = "muted", className }: StateFrameProps) {
  return (
    <div
      className={cn(
        "flex flex-col items-center justify-center text-center",
        compact ? "gap-2 px-4 py-6" : "gap-3 px-6 py-12",
        className,
      )}
    >
      <div
        className={cn(
          "flex items-center justify-center rounded-full border",
          compact ? "size-8" : "size-10",
          tone === "critical" ? "border-critical/25 bg-critical/10 text-critical-ink" : "bg-muted text-muted-foreground",
        )}
      >
        <Icon aria-hidden className={compact ? "size-4" : "size-5"} />
      </div>
      <div className="max-w-sm space-y-1">
        <p className="text-sm font-medium">{title}</p>
        {children && <div className="text-[13px] leading-relaxed text-muted-foreground">{children}</div>}
      </div>
      {action}
    </div>
  );
}

/** Nothing to show, and that is a fact about the data, not a failure. */
export function EmptyState({
  icon = SearchX,
  title,
  children,
  action,
  compact,
  className,
}: Omit<StateFrameProps, "icon" | "tone"> & { icon?: LucideIcon }) {
  return (
    <StateFrame icon={icon} title={title} action={action} compact={compact} className={className}>
      {children}
    </StateFrame>
  );
}

/** A request failed. Says whether the backend is down or answered with an error. */
export function ErrorState({
  error,
  onRetry,
  compact,
  className,
}: {
  error: unknown;
  onRetry?: () => void;
  compact?: boolean;
  className?: string;
}) {
  const api = error instanceof ApiError ? error : null;
  const unreachable = api?.isUnreachable ?? false;
  const title = unreachable
    ? "Can't reach the API"
    : api?.status === 403
      ? "You don't have access to this"
      : "Something went wrong";
  const body = unreachable
    ? "The backend did not answer. Check that it is running, then retry."
    : (api?.message ?? (error instanceof Error ? error.message : "Unexpected error."));
  return (
    <StateFrame
      icon={unreachable ? CloudOff : TriangleAlert}
      title={title}
      tone="critical"
      compact={compact}
      className={className}
      action={
        onRetry && (
          <Button variant="outline" size="sm" onClick={onRetry}>
            <RotateCw /> Retry
          </Button>
        )
      }
    >
      {body}
    </StateFrame>
  );
}

/** Skeleton rows while a list loads. */
export function LoadingRows({ rows = 5, className }: { rows?: number; className?: string }) {
  return (
    <div className={cn("space-y-2.5 p-4", className)} aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="flex items-center gap-3">
          <Skeleton className="h-4 w-1/3" />
          <Skeleton className="h-4 flex-1" />
          <Skeleton className="h-4 w-16" />
        </div>
      ))}
    </div>
  );
}

export function LoadingBlock({ height = 240, className }: { height?: number; className?: string }) {
  return <Skeleton className={cn("w-full", className)} style={{ height }} aria-busy="true" aria-label="Loading" />;
}

/**
 * A section whose backend feature has not landed yet. It names the feature and, on
 * request, the operations it expects, and never shows made-up numbers in their place.
 */
export function PendingEndpoint({
  needs,
  children,
  compact,
  className,
}: {
  needs: CapabilityKey | CapabilityKey[];
  children?: ReactNode;
  compact?: boolean;
  className?: string;
}) {
  const keys = Array.isArray(needs) ? needs : [needs];
  const caps = keys.map((k) => CAPABILITIES[k]);
  const ops = caps.flatMap((c) => c.operations);
  const available = ops.filter(hasOperation);
  const label = caps.map((c) => c.label).join(" · ");
  return (
    <StateFrame
      icon={PlugZap}
      compact={compact}
      className={className}
      title={available.length === ops.length ? "API ready, screen not wired yet" : "Not connected yet"}
    >
      <p>
        {children ?? (
          <>
            This section fills in when the backend serves <span className="text-foreground">{label}</span>.
          </>
        )}
      </p>
      <details className="mt-2 text-left text-xs">
        <summary className="cursor-pointer text-center text-muted-foreground/80 select-none hover:text-foreground">
          Expected endpoints
        </summary>
        <ul className="mt-2 space-y-0.5 rounded-md border bg-subtle px-3 py-2 font-mono text-[11px]">
          {ops.map((op) => (
            <li key={op} className="flex items-center justify-between gap-3">
              <span className="break-all">{op}</span>
              <span className={hasOperation(op) ? "text-success-ink" : "text-muted-foreground"}>
                {hasOperation(op) ? "in schema" : "missing"}
              </span>
            </li>
          ))}
        </ul>
      </details>
    </StateFrame>
  );
}
