"use client";

import { Check, ChevronDown, Coins, Sparkles, X } from "lucide-react";
import { useState } from "react";
import { StatusBadge, TONE_ICON } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { RelativeTime } from "@/components/relative-time";
import { formatETB, formatNumber } from "@/lib/format";
import {
  ACTION_KIND,
  ACTION_STATUS,
  POLICY_DECISION,
  type ActionKind,
  type ActionStatus,
  type PolicyDecision,
  statusMeta,
} from "@/lib/status";
import { cn } from "@/lib/utils";

export interface PolicyReasonView {
  code: string;
  message: string;
  effect: PolicyDecision;
}

/** What an action card needs; pages map the API's action model to this. */
export interface ActionView {
  id: string | number;
  kind: ActionKind | string;
  /** One line: "Send PO to Abay Pharma Supply · 14 lines". */
  title: string;
  /** Who/where in a few words: branch, supplier. */
  context?: string;
  /** Money committed, in santim. */
  value?: number | null;
  status: ActionStatus | string;
  policy: { decision: PolicyDecision | string; reasons: PolicyReasonView[] };
  /** The agent's reasoning summary, from the audit log. */
  why?: string | null;
  /** Key facts behind the decision, label → formatted value. */
  facts?: { label: string; value: string }[];
  createdAt: string;
  tokenCost?: { tokensIn: number; tokensOut: number } | null;
  /** The message the action would send (email to a supplier), shown under "Why". */
  preview?: { heading: string; body: string } | null;
}

export interface ActionCardProps {
  action: ActionView;
  onApprove?: (id: ActionView["id"]) => void;
  onReject?: (id: ActionView["id"], reason: string) => void;
  /** Which button is waiting on the server. */
  busy?: "approve" | "reject" | null;
  /** Owners decide; staff see the card read-only. */
  canDecide?: boolean;
  defaultOpen?: boolean;
  /** Called when "Why" opens or closes, e.g. to load the audit trail lazily. */
  onToggle?: (open: boolean) => void;
  className?: string;
}

/**
 * One proposed action, as the policy engine left it: what it is, what it costs, why
 * the agent wants it, why the policy held it, and the decision buttons.
 */
export function ActionCard({
  action,
  onApprove,
  onReject,
  busy = null,
  canDecide = true,
  defaultOpen = false,
  onToggle,
  className,
}: ActionCardProps) {
  const [open, setOpen] = useState(defaultOpen);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const kind = statusMeta(ACTION_KIND, action.kind);
  const status = statusMeta(ACTION_STATUS, action.status);
  const decision = statusMeta(POLICY_DECISION, action.policy.decision);
  const waiting = action.status === "pending_approval";
  const KindIcon = TONE_ICON[kind.tone];
  const blocking = action.policy.reasons.filter((r) => r.effect !== "auto");

  return (
    <article className={cn("rounded-xl border bg-card shadow-xs", waiting && "border-pending/30", className)}>
      <div className="flex items-start gap-3 p-4">
        <div className="hidden size-8 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground sm:flex">
          <KindIcon aria-hidden className="size-4" />
        </div>
        <div className="min-w-0 flex-1 space-y-1.5">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs font-medium text-muted-foreground">{kind.label}</span>
            <StatusBadge meta={status} />
          </div>
          <h3 className="text-sm leading-snug font-medium">{action.title}</h3>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
            {action.context && <span>{action.context}</span>}
            {action.value != null && (
              <span className="font-medium text-foreground tnum">{formatETB(action.value)}</span>
            )}
            <RelativeTime value={action.createdAt} />
          </div>
        </div>
        {waiting && canDecide && (
          <div className="hidden shrink-0 items-center gap-1.5 sm:flex">
            <Button variant="outline" size="sm" onClick={() => setRejecting(true)} disabled={busy !== null}>
              <X /> Reject
            </Button>
            <Button size="sm" onClick={() => onApprove?.(action.id)} disabled={busy !== null}>
              <Check /> {busy === "approve" ? "Approving…" : "Approve"}
            </Button>
          </div>
        )}
      </div>

      <div className="border-t">
        <button
          type="button"
          onClick={() => {
            setOpen(!open);
            onToggle?.(!open);
          }}
          aria-expanded={open}
          className="flex w-full items-center gap-2 px-4 py-2 text-left text-xs text-muted-foreground hover:text-foreground"
        >
          <Sparkles aria-hidden className="size-3.5" />
          <span className="font-medium">Why</span>
          <span className="truncate">{decision.label}{blocking.length > 0 && ` · ${blocking[0].message}`}</span>
          <ChevronDown aria-hidden className={cn("ml-auto size-3.5 shrink-0 transition-transform", open && "rotate-180")} />
        </button>
        {open && (
          <div className="space-y-3 px-4 pb-4 text-[13px]">
            {action.why && <p className="leading-relaxed text-foreground/90">{action.why}</p>}
            {action.preview && (
              <details className="rounded-lg border">
                <summary className="cursor-pointer px-3 py-2 text-xs font-medium text-muted-foreground select-none hover:text-foreground">
                  {action.preview.heading}
                </summary>
                <pre className="max-h-72 overflow-auto border-t px-3 py-2.5 font-sans text-xs leading-relaxed whitespace-pre-wrap scrollbar-thin">
                  {action.preview.body}
                </pre>
              </details>
            )}
            {action.facts && action.facts.length > 0 && (
              <dl className="grid grid-cols-2 gap-x-4 gap-y-2 rounded-lg bg-subtle p-3 text-xs sm:grid-cols-3">
                {action.facts.map((f) => (
                  <div key={f.label} className="min-w-0">
                    <dt className="text-muted-foreground">{f.label}</dt>
                    <dd className="mt-0.5 font-medium tnum">{f.value}</dd>
                  </div>
                ))}
              </dl>
            )}
            <div className="space-y-1.5">
              <p className="text-xs font-medium text-muted-foreground">Policy</p>
              <ul className="space-y-1">
                {action.policy.reasons.length === 0 && (
                  <li className="text-xs text-muted-foreground">Within every limit.</li>
                )}
                {action.policy.reasons.map((r) => (
                  <li key={r.code} className="flex items-start gap-2 text-xs">
                    <StatusBadge meta={statusMeta(POLICY_DECISION, r.effect)} label={undefined} className="mt-px" />
                    <span className="leading-5">{r.message}</span>
                  </li>
                ))}
              </ul>
            </div>
            {action.tokenCost && (
              <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <Coins aria-hidden className="size-3.5" />
                {formatNumber(action.tokenCost.tokensIn + action.tokenCost.tokensOut)} model tokens
              </p>
            )}
          </div>
        )}
      </div>

      {waiting && canDecide && (
        <div className="grid grid-cols-2 gap-2 border-t p-3 sm:hidden">
          <Button variant="outline" onClick={() => setRejecting(true)} disabled={busy !== null}>
            <X /> Reject
          </Button>
          <Button onClick={() => onApprove?.(action.id)} disabled={busy !== null}>
            <Check /> {busy === "approve" ? "Approving…" : "Approve"}
          </Button>
        </div>
      )}

      <Dialog open={rejecting} onOpenChange={setRejecting}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Reject this action?</DialogTitle>
            <DialogDescription>{action.title}</DialogDescription>
          </DialogHeader>
          <Textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="Reason (optional). The agent reads it when it re-plans."
            rows={3}
          />
          <DialogFooter>
            <DialogClose render={<Button variant="outline" />}>Cancel</DialogClose>
            <Button
              variant="destructive"
              disabled={busy !== null}
              onClick={() => {
                onReject?.(action.id, reason.trim());
                setRejecting(false);
                setReason("");
              }}
            >
              {busy === "reject" ? "Rejecting…" : "Reject action"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </article>
  );
}
