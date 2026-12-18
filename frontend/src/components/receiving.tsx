"use client";

import { ImageUp, RefreshCw } from "lucide-react";
import Image from "next/image";
import { useEffect, useId, useMemo, useRef, useState, type DragEvent } from "react";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import type { StatusMeta } from "@/lib/status";
import { cn } from "@/lib/utils";

/** The differences the three-way match reports (backend core/three_way_match.py). */
export const DIFFERENCE = {
  short: { label: "Short shipped", tone: "warning" },
  not_delivered: { label: "Not delivered", tone: "serious" },
  over: { label: "Over shipped", tone: "info" },
  billed_not_received: { label: "Billed, not received", tone: "serious" },
  above_confirmation: { label: "More than confirmed", tone: "info" },
  substitute: { label: "Substituted product", tone: "serious" },
  not_ordered: { label: "Not on the order", tone: "serious" },
  unmatched: { label: "Product not recognised", tone: "serious" },
  low_confidence_match: { label: "Unsure product match", tone: "warning" },
  duplicate_line: { label: "Line billed twice", tone: "serious" },
  missing_lot: { label: "No lot number", tone: "warning" },
  missing_expiry: { label: "No expiry date", tone: "warning" },
  expired: { label: "Already expired", tone: "critical" },
  short_shelf_life: { label: "Shelf life below minimum", tone: "critical" },
  price_above_confirmed: { label: "Price above confirmed", tone: "critical" },
  line_total_mismatch: { label: "Line total does not add up", tone: "warning" },
} as const satisfies Record<string, StatusMeta>;

export const REMEDY: Record<string, string> = {
  credit_note: "Credit note",
  return_for_credit: "Return for credit",
  replacement: "Replacement",
  deliver_balance: "Deliver the balance",
};

export const SEVERITY = {
  block: { label: "Blocks booking", tone: "critical" },
  review: { label: "Needs a person", tone: "warning" },
  claim: { label: "Claim", tone: "serious" },
  info: { label: "Note", tone: "neutral" },
} as const satisfies Record<string, StatusMeta>;

export const MATCH_STATUS = {
  clean: { label: "Matches the order", tone: "success" },
  differences: { label: "Differences found", tone: "warning" },
  needs_review: { label: "Needs review", tone: "serious" },
  ok: { label: "OK", tone: "success" },
  difference: { label: "Difference", tone: "warning" },
} as const satisfies Record<string, StatusMeta>;
export type DifferenceKind = keyof typeof DIFFERENCE;

export function DifferenceBadge({ kind }: { kind: DifferenceKind | string }) {
  const meta = (DIFFERENCE as Record<string, StatusMeta>)[kind] ?? { label: kind, tone: "neutral" as const };
  return <StatusBadge meta={meta} />;
}

const ACCEPT = "image/jpeg,image/png,image/webp,image/heic";
const MAX_BYTES = 10 * 1024 * 1024;

/**
 * Pick or drop an invoice photo. Shows the photo immediately (a local object URL, no
 * upload) so staff can check it is the right page before sending it for extraction.
 */
export function InvoiceDropzone({
  file,
  onFile,
  disabled,
  className,
}: {
  file: File | null;
  onFile: (f: File | null) => void;
  disabled?: boolean;
  className?: string;
}) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const url = useMemo(() => (file ? URL.createObjectURL(file) : null), [file]);
  useEffect(() => () => {
    if (url) URL.revokeObjectURL(url);
  }, [url]);

  const accept = (f: File | undefined) => {
    if (!f) return;
    if (!f.type.startsWith("image/")) return setError("That is not an image. Use a JPEG, PNG or WebP photo.");
    if (f.size > MAX_BYTES) return setError("The photo is over 10 MB. Retake it at a lower resolution.");
    setError(null);
    onFile(f);
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    if (!disabled) accept(e.dataTransfer.files[0]);
  };

  if (file && url) {
    return (
      <div className={cn("space-y-2", className)}>
        <div className="relative overflow-hidden rounded-lg border bg-muted">
          <Image src={url} alt="Invoice photo" width={1200} height={1600} unoptimized className="h-auto max-h-[70vh] w-full object-contain" />
        </div>
        <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
          <span className="truncate">{file.name}</span>
          <Button variant="ghost" size="sm" onClick={() => onFile(null)}>
            <RefreshCw /> Replace
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className={className}>
      <label
        htmlFor={id}
        onDragOver={(e) => {
          e.preventDefault();
          if (!disabled) setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
        className={cn(
          "flex cursor-pointer flex-col items-center justify-center gap-3 rounded-xl border-2 border-dashed px-6 py-12 text-center transition-colors",
          over ? "border-primary bg-primary/5" : "border-border hover:border-foreground/25 hover:bg-subtle",
          disabled && "pointer-events-none opacity-60",
        )}
      >
        <div className="flex size-10 items-center justify-center rounded-full bg-muted text-muted-foreground">
          <ImageUp aria-hidden className="size-5" />
        </div>
        <div className="space-y-1">
          <p className="text-sm font-medium">Photo of the delivery invoice</p>
          <p className="text-xs text-muted-foreground">Drop it here, or tap to take or choose a photo. JPEG, PNG or WebP, up to 10 MB.</p>
        </div>
        <input
          ref={input}
          id={id}
          type="file"
          accept={ACCEPT}
          capture="environment"
          className="sr-only"
          disabled={disabled}
          onChange={(e) => {
            accept(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
      </label>
      {error && (
        <p role="alert" className="mt-2 text-xs text-critical-ink">
          {error}
        </p>
      )}
    </div>
  );
}
