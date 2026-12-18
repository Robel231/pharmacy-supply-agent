import Link from "next/link";
import { cn } from "@/lib/utils";

/** The product mark: a pill-and-cross glyph, drawn inline so it themes with the text. */
export function BrandMark({ className }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={cn("flex size-7 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground", className)}
    >
      <svg viewBox="0 0 24 24" className="size-4" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
        <path d="M12 5v14M5 12h14" />
      </svg>
    </span>
  );
}

export function Brand({ compact, className }: { compact?: boolean; className?: string }) {
  return (
    <Link href="/" className={cn("flex min-w-0 items-center gap-2.5 rounded-md outline-none focus-visible:ring-2 focus-visible:ring-ring", className)}>
      <BrandMark />
      {!compact && (
        <span className="min-w-0 leading-tight">
          <span className="block truncate text-[13px] font-semibold">Supply Agent</span>
          <span className="block truncate text-[11px] text-muted-foreground">Pharmacy procurement</span>
        </span>
      )}
    </Link>
  );
}
