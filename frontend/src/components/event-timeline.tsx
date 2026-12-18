import { Bot, Building2, Clock, type LucideIcon, Store, UserRound } from "lucide-react";
import type { ReactNode } from "react";
import { TONE_DOT } from "@/components/status-badge";
import { formatDateTime } from "@/lib/format";
import type { Tone } from "@/lib/status";
import { cn } from "@/lib/utils";

export type EventActor = "agent" | "user" | "supplier" | "system" | "timer";

export interface TimelineEvent {
  id: string | number;
  at: string;
  title: string;
  description?: ReactNode;
  tone?: Tone;
  actor?: EventActor;
  /** Who, when it is a person or supplier: "Hana (owner)", "Abay Pharma". */
  actorName?: string;
}

const ACTOR_ICON: Record<EventActor, LucideIcon> = {
  agent: Bot,
  user: UserRound,
  supplier: Store,
  system: Building2,
  timer: Clock,
};

const ACTOR_LABEL: Record<EventActor, string> = {
  agent: "Agent",
  user: "Staff",
  supplier: "Supplier",
  system: "System",
  timer: "Timeout",
};

/** A vertical list of events, oldest first, e.g. a purchase order's state transitions. */
export function EventTimeline({
  events,
  className,
  newestFirst = false,
}: {
  events: TimelineEvent[];
  className?: string;
  newestFirst?: boolean;
}) {
  const ordered = newestFirst ? [...events].reverse() : events;
  return (
    <ol className={cn("relative", className)}>
      {ordered.map((e, i) => {
        const Icon = e.actor ? ACTOR_ICON[e.actor] : null;
        const last = i === ordered.length - 1;
        return (
          <li key={e.id} className="relative flex gap-3 pb-4 last:pb-0">
            {!last && <span aria-hidden className="absolute top-4 bottom-0 left-[5px] w-px bg-border" />}
            <span
              aria-hidden
              className={cn(
                "relative mt-1 size-[11px] shrink-0 rounded-full ring-4 ring-card",
                TONE_DOT[e.tone ?? "neutral"],
              )}
            />
            <div className="min-w-0 flex-1 space-y-0.5">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3">
                <p className="text-[13px] font-medium">{e.title}</p>
                <time dateTime={e.at} className="text-xs text-muted-foreground tnum">
                  {formatDateTime(e.at)}
                </time>
              </div>
              {e.actor && (
                <p className="flex items-center gap-1 text-xs text-muted-foreground">
                  {Icon && <Icon aria-hidden className="size-3" />}
                  {e.actorName ?? ACTOR_LABEL[e.actor]}
                </p>
              )}
              {e.description && <div className="pt-0.5 text-xs leading-relaxed text-muted-foreground">{e.description}</div>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
