"use client";

import { useMutation } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { api, unwrap } from "@/lib/api/client";
import type { PlanLine } from "@/lib/api/types";
import { formatETB, formatNumber } from "@/lib/format";

const BINDING: Record<string, string> = {
  budget: "Weekly budget",
  moq: "Supplier minimum order quantity",
  min_order_value: "Supplier minimum order value",
  pack_size: "Pack size rounding",
  shelf_life: "Shelf-life cap",
  price_break: "Price break",
};

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 text-sm font-medium tnum">{value}</dd>
    </div>
  );
}

/** The solver's reasons for one plan line, and an on-demand explanation in words. */
export function PlanLineSheet({ line, planId, onClose }: { line: PlanLine | null; planId: number; onClose: () => void }) {
  const explain = useMutation({
    mutationFn: (l: PlanLine) =>
      unwrap(api.POST("/api/v1/plan/explain", { body: { plan_run_id: planId, product_id: l.product_id, branch_id: l.branch_id } })),
  });

  return (
    <Sheet
      open={line !== null}
      onOpenChange={(o) => {
        if (!o) {
          onClose();
          explain.reset();
        }
      }}
    >
      <SheetContent side="right" className="w-full gap-0 overflow-y-auto p-0 sm:max-w-lg">
        {line && (
          <>
            <SheetHeader className="border-b px-5 py-4">
              <SheetTitle className="pr-8 leading-snug">{line.product}</SheetTitle>
              <SheetDescription>
                {line.branch} · {line.supplier} · {line.packs} × {line.pack_size}
              </SheetDescription>
              <div className="flex flex-wrap gap-1.5 pt-1">
                {line.abc && <StatusBadge tone="neutral" icon={null} label={`Class ${line.abc}${line.xyz ?? ""}`} />}
                {line.is_essential && <StatusBadge tone="info" label="Essential medicine" />}
                {line.is_controlled && <StatusBadge tone="serious" label="Controlled" />}
              </div>
            </SheetHeader>
            <div className="space-y-5 px-5 py-4">
              <dl className="grid grid-cols-2 gap-4">
                <Fact label="Cost" value={formatETB(line.cost)} />
                <Fact label="Price per pack" value={formatETB(line.price_per_pack, { cents: true })} />
                <Fact label="Protected sales" value={formatETB(line.protected_sales)} />
                <Fact label="Protected margin" value={formatETB(line.protected_margin)} />
                <Fact label="Stock position" value={`${formatNumber(line.why.position)} units`} />
                <Fact label="Reorder point" value={`${formatNumber(line.why.reorder_point)} units`} />
                <Fact label="Target stock" value={`${formatNumber(line.why.target_stock)} units`} />
                <Fact label="Need" value={`${formatNumber(line.why.need_units)} units`} />
                <Fact label="Daily demand" value={line.daily_mean.toFixed(1)} />
                <Fact label="Cover after" value={line.why.cover_days_after != null ? `${line.why.cover_days_after.toFixed(0)} days` : "—"} />
                <Fact label="Forecast error" value={line.wape != null ? `${(line.wape * 100).toFixed(0)}% WAPE` : "—"} />
                <Fact label="Supplier risk cost" value={formatETB(line.why.risk_cost)} />
              </dl>
              {line.why.binding.length > 0 && (
                <div className="space-y-1.5">
                  <p className="text-xs font-medium text-muted-foreground">Constraints that bound this line</p>
                  <div className="flex flex-wrap gap-1.5">
                    {line.why.binding.map((b) => (
                      <StatusBadge key={b} tone="warning" label={BINDING[b] ?? b.replace(/_/g, " ")} />
                    ))}
                  </div>
                </div>
              )}
              {line.why.alternatives.length > 0 && (
                <div className="space-y-1.5">
                  <p className="text-xs font-medium text-muted-foreground">Suppliers not chosen</p>
                  <ul className="divide-y rounded-lg border text-[13px]">
                    {line.why.alternatives.map((a) => (
                      <li key={a.supplier_id} className="flex items-start justify-between gap-3 px-3 py-2">
                        <span className="min-w-0">
                          <span className="font-medium">{a.supplier}</span>
                          <span className="block text-xs text-muted-foreground">{a.reason}</span>
                        </span>
                        <span className="shrink-0 text-xs tnum">{formatETB(a.unit_cost, { cents: true })}/unit</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <div className="space-y-2 rounded-lg border p-3">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs font-medium">In plain words</p>
                  <Button size="sm" variant="outline" disabled={explain.isPending} onClick={() => explain.mutate(line)}>
                    <Sparkles /> {explain.isPending ? "Explaining…" : explain.data ? "Explain again" : "Explain"}
                  </Button>
                </div>
                {explain.data && <p className="text-[13px] leading-relaxed whitespace-pre-wrap">{explain.data.text}</p>}
                {explain.isError && <p className="text-xs text-critical-ink">{explain.error.message}</p>}
                {!explain.data && !explain.isError && (
                  <p className="text-xs text-muted-foreground">The model explains the solver&apos;s numbers above; it does not change them.</p>
                )}
              </div>
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}
