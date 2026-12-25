"use client";

import { ArrowDownLeft, ArrowUpRight, ChevronDown, ShieldAlert } from "lucide-react";
import { useState } from "react";
import { StatusBadge } from "@/components/status-badge";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

export interface EmailMessageView {
  id: string | number;
  direction: "inbound" | "outbound";
  from: string;
  to: string;
  subject: string;
  sentAt: string;
  body: string;
  /** What the parser extracted from an inbound reply, label → value. */
  extracted?: { label: string; value: string }[];
  /** The parser flagged instructions in the email (it has no tools, so they changed nothing). */
  injectionFlagged?: boolean;
}

/**
 * A supplier conversation. Outbound mail is the agent's; inbound mail is untrusted
 * data: it shows what the no-tools parser read from it and any flagged instructions.
 * The newest message is open; older ones collapse to one line.
 */
export function EmailThread({ messages, className }: { messages: EmailMessageView[]; className?: string }) {
  const [openIds, setOpenIds] = useState<Set<string | number>>(
    () => new Set(messages.length ? [messages[messages.length - 1].id] : []),
  );
  // A reply that arrives while the thread is on screen opens too.
  const newest = messages.at(-1)?.id;
  const [seenNewest, setSeenNewest] = useState(newest);
  if (newest !== undefined && newest !== seenNewest) {
    setSeenNewest(newest);
    setOpenIds((s) => new Set([...s, newest]));
  }
  const toggle = (id: string | number) =>
    setOpenIds((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div className={cn("space-y-2", className)}>
      {messages.map((m) => {
        const open = openIds.has(m.id);
        const inbound = m.direction === "inbound";
        const DirIcon = inbound ? ArrowDownLeft : ArrowUpRight;
        return (
          <article
            key={m.id}
            className={cn(
              "rounded-lg border bg-card",
              inbound ? "border-l-2 border-l-neutral/40" : "border-l-2 border-l-primary/50",
            )}
          >
            <button
              type="button"
              onClick={() => toggle(m.id)}
              aria-expanded={open}
              className="flex w-full items-start gap-2.5 px-3 py-2.5 text-left"
            >
              <DirIcon aria-hidden className={cn("mt-0.5 size-3.5 shrink-0", inbound ? "text-muted-foreground" : "text-primary")} />
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="truncate text-[13px] font-medium">{inbound ? m.from : `To ${m.to}`}</span>
                  <time dateTime={m.sentAt} className="shrink-0 text-xs text-muted-foreground tnum">
                    {formatDateTime(m.sentAt)}
                  </time>
                </div>
                {!open && <p className="truncate text-xs text-muted-foreground">{m.body.replace(/\s+/g, " ")}</p>}
              </div>
              {m.injectionFlagged && <ShieldAlert aria-label="Instructions flagged" className="mt-0.5 size-3.5 shrink-0 text-serious-ink" />}
              <ChevronDown aria-hidden className={cn("mt-0.5 size-3.5 shrink-0 text-muted-foreground transition-transform", open && "rotate-180")} />
            </button>
            {open && (
              <div className="space-y-3 border-t px-3 pt-2.5 pb-3">
                <div className="space-y-0.5 text-xs text-muted-foreground">
                  <p>
                    <span className="text-foreground/80">{m.from}</span> → {m.to}
                  </p>
                  <p className="font-medium text-foreground">{m.subject}</p>
                </div>
                <div className="text-[13px] leading-relaxed whitespace-pre-wrap">{m.body}</div>
                {inbound && (m.extracted?.length || m.injectionFlagged) ? (
                  <div className="space-y-2 rounded-md bg-subtle p-2.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-xs font-medium">Read by the parser as data</span>
                      {m.injectionFlagged && (
                        <StatusBadge tone="serious" label="Embedded instructions ignored" icon={ShieldAlert} />
                      )}
                    </div>
                    {m.extracted && m.extracted.length > 0 && (
                      <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs sm:grid-cols-3">
                        {m.extracted.map((f) => (
                          <div key={f.label}>
                            <dt className="text-muted-foreground">{f.label}</dt>
                            <dd className="font-medium tnum">{f.value}</dd>
                          </div>
                        ))}
                      </dl>
                    )}
                  </div>
                ) : null}
              </div>
            )}
          </article>
        );
      })}
    </div>
  );
}
