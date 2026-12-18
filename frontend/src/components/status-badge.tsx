import {
  CircleCheck,
  CircleDashed,
  CircleDot,
  Clock3,
  Hourglass,
  type LucideIcon,
  OctagonAlert,
  ShieldAlert,
} from "lucide-react";
import { cn } from "@/lib/utils";
import type { StatusMeta, Tone } from "@/lib/status";

export const TONE_ICON: Record<Tone, LucideIcon> = {
  critical: OctagonAlert,
  serious: ShieldAlert,
  warning: Clock3,
  pending: Hourglass,
  info: CircleDot,
  success: CircleCheck,
  neutral: CircleDashed,
};

/** Tinted background, hue border and readable ink for each tone. */
export const TONE_CLASSES: Record<Tone, string> = {
  critical: "bg-critical/10 text-critical-ink border-critical/25",
  serious: "bg-serious/12 text-serious-ink border-serious/30",
  warning: "bg-warning/14 text-warning-ink border-warning/35",
  pending: "bg-pending/10 text-pending-ink border-pending/25",
  info: "bg-info/10 text-info-ink border-info/25",
  success: "bg-success/10 text-success-ink border-success/25",
  neutral: "bg-neutral/10 text-neutral-ink border-neutral/25",
};

export const TONE_DOT: Record<Tone, string> = {
  critical: "bg-critical",
  serious: "bg-serious",
  warning: "bg-warning",
  pending: "bg-pending",
  info: "bg-info",
  success: "bg-success",
  neutral: "bg-neutral",
};

interface StatusBadgeProps {
  meta?: StatusMeta;
  tone?: Tone;
  label?: string;
  icon?: LucideIcon | null;
  size?: "sm" | "md";
  className?: string;
}

/** A status is always an icon plus a word, never colour alone. */
export function StatusBadge({ meta, tone, label, icon, size = "sm", className }: StatusBadgeProps) {
  const t = meta?.tone ?? tone ?? "neutral";
  const text = meta?.label ?? label ?? "";
  const Icon = icon === null ? null : (icon ?? TONE_ICON[t]);
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center gap-1 rounded-full border font-medium whitespace-nowrap",
        size === "sm" ? "h-5 px-1.5 text-[11px]" : "h-6 px-2 text-xs",
        TONE_CLASSES[t],
        className,
      )}
    >
      {Icon && <Icon aria-hidden className={size === "sm" ? "size-3" : "size-3.5"} strokeWidth={2.25} />}
      {text}
    </span>
  );
}

/** A small dot with a label, for dense rows and legends. */
export function StatusDot({ tone, label, className }: { tone: Tone; label: string; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-1.5 text-xs text-muted-foreground", className)}>
      <span aria-hidden className={cn("size-2 rounded-full", TONE_DOT[tone])} />
      {label}
    </span>
  );
}
