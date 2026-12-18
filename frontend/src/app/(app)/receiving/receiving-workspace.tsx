"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CheckCheck, ShieldAlert, Upload } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { toast } from "sonner";
import { type Column, DataTable } from "@/components/data-table";
import { Panel } from "@/components/page";
import { DIFFERENCE, InvoiceDropzone, MATCH_STATUS, REMEDY, SEVERITY } from "@/components/receiving";
import { EmptyState, ErrorState, LoadingRows } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { ApiError } from "@/lib/api/client";
import { useOrders } from "@/lib/api/queries";
import type { ReceivingClaimOut, ReceivingLineOut, ReceivingOut } from "@/lib/api/types";
import { formatDate, formatETB, formatNumber } from "@/lib/format";
import { statusMeta } from "@/lib/status";

const RECEIVABLE = new Set(["confirmed", "partly_confirmed", "shipped"]);

/** Multipart and form posts go through fetch (same origin, session cookie); errors become ApiError. */
async function postForm(path: string, body: FormData): Promise<ReceivingOut> {
  let res: Response;
  try {
    res = await fetch(path, { method: "POST", body, credentials: "include" });
  } catch (e) {
    throw new ApiError(0, e instanceof Error ? e.message : "Network error");
  }
  const data = (await res.json().catch(() => null)) as unknown;
  if (!res.ok) {
    const detail = (data as { detail?: unknown } | null)?.detail;
    throw new ApiError(res.status, typeof detail === "string" ? detail : `${res.status} ${res.statusText}`, detail);
  }
  return data as ReceivingOut;
}

const LINE_COLUMNS: Column<ReceivingLineOut>[] = [
  { id: "no", header: "#", width: "w-10", cell: (l) => <span className="text-muted-foreground tnum">{l.line_no}</span>, hideOnMobile: true },
  {
    id: "product",
    header: "Invoice line",
    primary: true,
    cell: (l) => (
      <div className="min-w-0">
        <div className="truncate font-medium" title={l.product_text}>
          {l.product_text}
        </div>
        <div className="text-xs text-muted-foreground">
          {l.lot ? `Lot ${l.lot}` : "No lot"} · {l.expiry ? `exp. ${formatDate(l.expiry)}` : "no expiry"}
          {l.shelf_life_days != null && ` · ${formatNumber(l.shelf_life_days)} days left`}
        </div>
      </div>
    ),
  },
  {
    id: "units",
    header: "Billed / received",
    align: "right",
    cell: (l) => (
      <span className={l.units_received < l.units_billed ? "text-warning-ink" : undefined}>
        {formatNumber(l.units_billed)} / {formatNumber(l.units_received)}
      </span>
    ),
  },
  {
    id: "price",
    header: "Price/pack",
    align: "right",
    cell: (l) => (
      <span className="whitespace-nowrap">
        <span className={l.agreed_price_per_pack != null && l.price_per_pack > l.agreed_price_per_pack ? "font-medium text-critical-ink" : undefined}>
          {formatETB(l.price_per_pack, { cents: true })}
        </span>
        {l.agreed_price_per_pack != null && l.agreed_price_per_pack !== l.price_per_pack && (
          <span className="block text-xs text-muted-foreground">agreed {formatETB(l.agreed_price_per_pack, { cents: true })}</span>
        )}
      </span>
    ),
  },
  { id: "book", header: "To book", align: "right", cell: (l) => formatNumber(l.suggested_units_to_book) },
  {
    id: "status",
    header: "Check",
    cell: (l) =>
      l.issues.length === 0 ? (
        <StatusBadge meta={statusMeta(MATCH_STATUS, l.status)} />
      ) : (
        <div className="flex flex-wrap gap-1">
          {l.issues.map((i, n) => (
            <span key={n} title={i.detail}>
              <StatusBadge meta={statusMeta(DIFFERENCE, i.kind)} />
            </span>
          ))}
        </div>
      ),
  },
];

function Claim({ c }: { c: ReceivingClaimOut }) {
  return (
    <li className="space-y-1 px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <StatusBadge meta={statusMeta(DIFFERENCE, c.kind)} />
        <span className="text-sm font-semibold tnum">{formatETB(c.amount)}</span>
      </div>
      <p className="text-[13px] leading-relaxed">{c.description}</p>
      <p className="text-xs text-muted-foreground">
        {REMEDY[c.remedy] ?? c.remedy} · {formatNumber(c.units)} units
        {c.invoice_line_no != null && ` · invoice line ${c.invoice_line_no}`}
      </p>
    </li>
  );
}

function Totals({ r }: { r: ReceivingOut }) {
  const rows: [string, number][] = [
    ["Invoice total", r.invoice_total],
    ["Credit claimed", r.credit_claimed],
    ["Goods claimed (replacement or balance)", r.goods_claimed_value],
  ];
  return (
    <dl className="space-y-1.5 border-t px-4 py-3 text-[13px]">
      {rows.map(([k, v]) => (
        <div key={k} className="flex justify-between gap-3">
          <dt className="text-muted-foreground">{k}</dt>
          <dd className="tnum">{formatETB(v)}</dd>
        </div>
      ))}
      <div className="flex justify-between gap-3 border-t pt-1.5 font-semibold">
        <dt>Payable after claims</dt>
        <dd className="tnum">{formatETB(r.payable_after_claims)}</dd>
      </div>
    </dl>
  );
}

/**
 * Receive a delivery: pick the order, upload the invoice photo, check what the vision
 * model read against the order and the supplier's confirmation, then book it. Any
 * difference drafts a claim email that waits in Approvals.
 */
export function ReceivingWorkspace() {
  const qc = useQueryClient();
  const orders = useOrders();
  const [poId, setPoId] = useState<number | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<ReceivingOut | null>(null);
  const [booked, setBooked] = useState<ReceivingOut | null>(null);

  const receivable = useMemo(
    () => (orders.data ?? []).filter((o) => RECEIVABLE.has(o.status)).sort((a, b) => b.id - a.id),
    [orders.data],
  );
  const order = receivable.find((o) => o.id === poId) ?? null;

  const extract = useMutation({
    mutationFn: ({ id, f }: { id: number; f: File }) => {
      const fd = new FormData();
      fd.append("image", f);
      return postForm(`/api/v1/receiving/${id}/extract`, fd);
    },
    onSuccess: (r) => {
      setResult(r);
      setBooked(null);
    },
    onError: (e) => toast.error(e.message),
  });

  const confirm = useMutation({
    mutationFn: ({ id, r }: { id: number; r: ReceivingOut }) => {
      const fd = new FormData();
      fd.append("extraction", JSON.stringify(r.extraction));
      return postForm(`/api/v1/receiving/${id}/confirm`, fd);
    },
    onSuccess: (r) => {
      setBooked(r);
      setResult(r);
      for (const key of [["orders"], ["actions"], ["audit"], ["expiry"]]) void qc.invalidateQueries({ queryKey: key });
      toast.success(
        r.claim_action_id != null
          ? `Booked ${r.batch_ids.length} batches; a claim waits for approval`
          : `Booked ${r.batch_ids.length} batches`,
      );
    },
    onError: (e) => toast.error(e.message),
  });

  const reset = () => {
    setResult(null);
    setBooked(null);
    extract.reset();
    confirm.reset();
  };

  const notes = typeof result?.extraction.notes === "string" ? result.extraction.notes : null;

  return (
    <div className="space-y-5">
      <Panel title="Order being received" description="Confirmed, partly confirmed or shipped orders">
        {orders.isPending ? (
          <LoadingRows rows={1} className="p-0" />
        ) : orders.isError ? (
          <ErrorState compact error={orders.error} onRetry={() => void orders.refetch()} />
        ) : receivable.length === 0 ? (
          <EmptyState compact title="No order is waiting to be received" />
        ) : (
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <select
              aria-label="Order being received"
              value={poId ?? ""}
              onChange={(e) => {
                setPoId(e.target.value ? Number(e.target.value) : null);
                reset();
              }}
              className="h-9 w-full min-w-0 rounded-md border bg-background px-2 text-[13px] sm:max-w-lg"
            >
              <option value="">Choose an order…</option>
              {receivable.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.reference} · {o.supplier} → {o.branch} · {formatETB(o.total_value)}
                </option>
              ))}
            </select>
            {order && (
              <Link href={`/orders/${order.id}`} className="text-xs text-primary underline-offset-2 hover:underline">
                Open the order
              </Link>
            )}
          </div>
        )}
      </Panel>

      <div className="grid gap-5 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <Panel
          title="Invoice photo"
          description="Taken on a phone or scanned"
          actions={
            file && (
              <Button
                size="sm"
                disabled={!order || extract.isPending || booked !== null}
                title={order ? undefined : "Choose the order first"}
                onClick={() => order && extract.mutate({ id: order.id, f: file })}
              >
                <Upload /> {extract.isPending ? "Reading…" : "Read invoice"}
              </Button>
            )
          }
        >
          <InvoiceDropzone
            file={file}
            onFile={(f) => {
              setFile(f);
              reset();
            }}
          />
        </Panel>

        <div className="space-y-5">
          <Panel
            flush
            title="Extracted lines"
            description={
              result
                ? `${String(result.extraction.supplier_name ?? "")}${result.extraction.invoice_number ? ` · invoice ${String(result.extraction.invoice_number)}` : ""} against ${result.po_reference}`
                : "Product, quantity, lot, expiry and price, matched to the catalogue and the order"
            }
            actions={result && <StatusBadge meta={statusMeta(MATCH_STATUS, result.status)} />}
          >
            {extract.isPending ? (
              <LoadingRows rows={5} />
            ) : result ? (
              <DataTable rows={result.lines} columns={LINE_COLUMNS} getRowId={(l) => l.line_no} cardsBelow="sm" caption="Extracted invoice lines" />
            ) : (
              <EmptyState compact title="Nothing read yet">
                Choose the order, add the invoice photo, then read it. Nothing is booked until you confirm.
              </EmptyState>
            )}
          </Panel>

          {result && (
            <Panel flush title="Differences" description="What does not match the order or the confirmation, with the drafted remedy">
              {notes && (
                <div className="flex gap-2 border-b bg-serious/5 px-4 py-3 text-xs">
                  <ShieldAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-serious-ink" />
                  <div>
                    <p className="font-medium">Printed remark on the invoice, treated as data only</p>
                    <p className="mt-0.5 text-muted-foreground">“{notes}”</p>
                  </div>
                </div>
              )}
              {result.arithmetic_issues.length > 0 && (
                <ul className="space-y-1 border-b px-4 py-3 text-xs text-warning-ink">
                  {result.arithmetic_issues.map((a) => (
                    <li key={a}>{a}</li>
                  ))}
                </ul>
              )}
              {result.claims.length ? (
                <ul className="divide-y">
                  {result.claims.map((c, i) => (
                    <Claim key={i} c={c} />
                  ))}
                </ul>
              ) : (
                <EmptyState compact title="No differences">
                  The invoice matches the order and the confirmation.
                </EmptyState>
              )}
              {result.lines.some((l) => l.issues.some((i) => i.severity !== "claim")) && (
                <ul className="space-y-1.5 border-t px-4 py-3 text-xs">
                  {result.lines.flatMap((l) =>
                    l.issues
                      .filter((i) => i.severity !== "claim")
                      .map((i, n) => (
                        <li key={`${l.line_no}-${n}`} className="flex flex-wrap items-center gap-1.5">
                          <StatusBadge meta={statusMeta(SEVERITY, i.severity)} />
                          <span className="text-muted-foreground">
                            Line {l.line_no}: {i.detail}
                          </span>
                        </li>
                      )),
                  )}
                </ul>
              )}
              <Totals r={result} />
              <div className="flex flex-wrap items-center justify-end gap-2 border-t px-4 py-3">
                {booked ? (
                  <>
                    <span className="mr-auto flex items-center gap-1.5 text-xs text-success-ink">
                      <CheckCheck aria-hidden className="size-4" /> Booked {booked.batch_ids.length} batches; {booked.po_reference} is received.
                    </span>
                    {booked.claim_action_id != null && (
                      <Link href="/approvals" className={buttonVariants({ variant: "outline", size: "sm" })}>
                        Claim #{booked.claim_action_id} in approvals
                      </Link>
                    )}
                  </>
                ) : (
                  <>
                    <span className="mr-auto text-xs text-muted-foreground">
                      Books one batch per matched line with its lot and expiry{result.claims.length ? ", and drafts the claim email for approval" : ""}.
                    </span>
                    <Button size="sm" disabled={confirm.isPending || !order} onClick={() => order && confirm.mutate({ id: order.id, r: result })}>
                      <CheckCheck /> {confirm.isPending ? "Booking…" : "Confirm and book"}
                    </Button>
                  </>
                )}
              </div>
            </Panel>
          )}
        </div>
      </div>
    </div>
  );
}
