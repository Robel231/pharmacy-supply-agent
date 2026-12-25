"use client";

import { ArrowLeft, ArrowRight, CalendarRange, Gauge, PackageOpen, PackageSearch, ShieldAlert } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type CalendarMarker, ForecastChart } from "@/components/charts/forecast-chart";
import { WeekdayProfile } from "@/components/charts/weekday-profile";
import { type Column, DataTable } from "@/components/data-table";
import { KpiCard, KpiGrid } from "@/components/kpi-card";
import { PageHeader, Panel } from "@/components/page";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { buttonVariants } from "@/components/ui/button";
import { useInventoryDetail } from "@/lib/api/inventory";
import { isNotFound } from "@/lib/api/queries";
import type {
  BatchLineOut,
  DemandEventOut,
  InventoryDetailOut,
  LinePlanOut,
  OpenOrderLineOut,
  OpenTransferLineOut,
} from "@/lib/api/types";
import {
  daysUntil,
  formatDate,
  formatDayShort,
  formatEffect,
  formatETB,
  formatNumber,
  formatPercent,
  formatUnits,
} from "@/lib/format";
import {
  BATCH_STATUS,
  BINDING_LABEL,
  DEFERRED_REASON,
  expiryMeta,
  PLAN_OUTCOME,
  plainWords,
  PO_STATUS,
  STOCK_STATUS,
  statusMeta,
  TRANSFER_STATUS,
} from "@/lib/status";
import { cn } from "@/lib/utils";
import { lastListSearch } from "./list-params";
import { SlowLoadNote } from "./inventory-view";
import { formatCover, formatRisk } from "./words";

/** An effect this small is noise to a reader; it stays in the event list, not on the chart. */
const CHART_MIN_EFFECT = 0.05;

/** An API day (`YYYY-MM-DD`) as an instant on that Addis day, for the formatters. */
const noon = (day: string) => `${day}T12:00:00+03:00`;

function dayRange(start: string, end: string): string {
  return start === end ? formatDayShort(noon(start)) : `${formatDayShort(noon(start))} – ${formatDayShort(noon(end))}`;
}

/** Back to the list as it was left, with its filters. */
export function BackToInventory() {
  const router = useRouter();
  return (
    <Link
      href="/inventory"
      onClick={(e) => {
        const search = lastListSearch();
        if (!search || e.metaKey || e.ctrlKey || e.shiftKey) return;
        e.preventDefault();
        router.push(`/inventory${search}`);
      }}
      className={buttonVariants({ variant: "ghost", size: "sm", className: "-ml-2" })}
    >
      <ArrowLeft /> Inventory
    </Link>
  );
}

function PlanDecision({ plan }: { plan: LinePlanOut | null }) {
  if (!plan)
    return (
      <Panel title="In the plan">
        <EmptyState compact title="No morning plan has run yet" />
      </Panel>
    );
  const binding = plan.buy?.why.binding ?? [];
  return (
    <Panel
      title={plan.is_today ? "In today's plan" : `In the plan of ${formatDayShort(noon(plan.plan_date))}`}
      actions={<StatusBadge meta={statusMeta(PLAN_OUTCOME, plan.outcome)} size="md" />}
    >
      <div className="space-y-3">
        <p className="text-[13px] leading-relaxed">{plan.reason}</p>
        {plan.deferred && !plan.buy && (
          <p className="text-[13px] leading-relaxed text-muted-foreground">
            {plainWords(DEFERRED_REASON, plan.deferred.reason)}.
          </p>
        )}
        {plan.buy && (
          <p className="text-[13px] text-muted-foreground tnum">
            Costs {formatETB(plan.buy.cost)} and protects {formatETB(plan.buy.protected_sales)} of expected sales.
          </p>
        )}
        {binding.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {binding.map((b) => (
              <StatusBadge key={b} tone="warning" label={plainWords(BINDING_LABEL, b)} />
            ))}
          </div>
        )}
        <Link href="/plan" className="inline-flex items-center gap-1 text-[13px] font-medium text-primary hover:underline">
          Open the buying plan <ArrowRight aria-hidden className="size-3.5" />
        </Link>
      </div>
    </Panel>
  );
}

function Step({ label, value, note, strong }: { label: string; value: string; note?: string; strong?: boolean }) {
  return (
    <div className={cn("flex items-baseline justify-between gap-4 py-2", strong && "font-medium")}>
      <dt className="min-w-0">
        {label}
        {note && <span className="block text-xs font-normal text-muted-foreground">{note}</span>}
      </dt>
      <dd className="shrink-0 tnum">{value}</dd>
    </div>
  );
}

/** Where the reorder point and the target come from, as the policy computed them. */
function PolicyPanel({ d }: { d: InventoryDetailOut }) {
  const { line } = d;
  return (
    <Panel title="When to reorder" description={`Class ${line.abc}${line.xyz}, planned for ${formatPercent(d.service_level)} availability`}>
      <dl className="divide-y text-[13px]">
        <Step label="Sales while waiting for a delivery" value={formatUnits(line.reorder_point - d.safety_stock)} />
        <Step
          label="Safety stock"
          note="for days that sell more, and deliveries that come late"
          value={`+ ${formatUnits(d.safety_stock)}`}
        />
        <Step strong label="Reorder point" note="order when stock and open orders fall below this" value={formatUnits(line.reorder_point)} />
        <Step
          strong
          label="Target stock"
          note={`covers ${formatNumber(d.cover_period_days)} days: the delivery time and the wait until the next order`}
          value={formatUnits(line.target_stock)}
        />
        <Step
          label="Stock position today"
          note={
            line.expected_to_expire > 0
              ? `on hand and on order, less ${formatNumber(line.expected_to_expire)} expected to expire`
              : "on hand and on order"
          }
          value={formatNumber(line.position)}
        />
      </dl>
    </Panel>
  );
}

function EventList({ events, today }: { events: DemandEventOut[]; today: string }) {
  if (events.length === 0)
    return <EmptyState compact icon={CalendarRange} title="No holiday, fasting or weather effect in these weeks" />;
  // coming events first, soonest at the top; then the past ones, latest first
  const ahead = events.filter((e) => e.end >= today).sort((a, b) => a.start.localeCompare(b.start));
  const past = events.filter((e) => e.end < today).sort((a, b) => b.start.localeCompare(a.start));
  return (
    <ul className="max-h-72 divide-y overflow-y-auto text-[13px] scrollbar-thin">
      {[...ahead, ...past].map((e) => (
        <li key={`${e.key}-${e.start}`} className={cn("flex items-baseline justify-between gap-4 px-4 py-2", e.end < today && "text-muted-foreground")}>
          <span className="min-w-0">
            {e.name}
            <span className="block text-xs text-muted-foreground">
              {dayRange(e.start, e.end)}
              {e.end < today && " · past"}
            </span>
          </span>
          <span className="shrink-0 font-medium tnum">{formatEffect(e.multiplier)}</span>
        </li>
      ))}
    </ul>
  );
}

const BATCH_COLUMNS: Column<BatchLineOut>[] = [
  { id: "lot", header: "Lot", primary: true, cell: (b) => <span className="font-mono text-xs">{b.lot_number}</span> },
  {
    id: "status",
    header: "Status",
    cell: (b) => <StatusBadge meta={b.status === "expired" ? { label: "Expired", tone: "critical" } : statusMeta(BATCH_STATUS, b.status)} />,
  },
  { id: "qty", header: "Units", align: "right", cell: (b) => formatNumber(b.qty) },
  {
    id: "expiry",
    header: "Expires",
    cell: (b) => (
      <span className="inline-flex items-center gap-2 whitespace-nowrap">
        {formatDate(noon(b.expiry_date))}
        {b.days_left <= 90 && b.days_left >= 0 && <StatusBadge meta={expiryMeta(b.days_left)} />}
      </span>
    ),
  },
  {
    id: "unsold",
    header: "Expected to expire",
    align: "right",
    cell: (b) =>
      b.expected_unsold === null ? (
        <span className="text-muted-foreground">not for sale</span>
      ) : b.expected_unsold < 0.5 ? (
        "0"
      ) : (
        <span className="text-serious-ink">{formatNumber(b.expected_unsold)}</span>
      ),
  },
  { id: "supplier", header: "Supplier", cell: (b) => b.supplier ?? <span className="text-muted-foreground">Unknown</span> },
  { id: "value", header: "Value", align: "right", cell: (b) => <span className="whitespace-nowrap">{formatETB(b.value)}</span> },
];

function OrderRow({ o }: { o: OpenOrderLineOut }) {
  const late = o.counted && o.expected_at !== null && daysUntil(o.expected_at) < 0;
  return (
    <li>
      <Link href={`/orders/${o.po_id}`} className="flex items-start justify-between gap-3 px-4 py-2.5 hover:bg-muted/50">
        <span className="min-w-0">
          <span className="block truncate font-medium">{o.supplier}</span>
          <span className={cn("block text-xs", late ? "text-serious-ink" : "text-muted-foreground")}>
            <span className="font-mono">{o.reference}</span>
            {o.expected_at && ` · ${late ? "was due" : "due"} ${formatDayShort(o.expected_at)}`}
            {!o.counted && " · not approved, so not counted as on order"}
          </span>
        </span>
        <span className="flex shrink-0 flex-col items-end gap-1">
          <span className="tnum">{formatNumber(o.units)} units</span>
          <StatusBadge meta={statusMeta(PO_STATUS, o.status)} />
        </span>
      </Link>
    </li>
  );
}

function TransferRow({ t }: { t: OpenTransferLineOut }) {
  return (
    <li className="flex items-start justify-between gap-3 px-4 py-2.5">
      <span className="min-w-0">
        <span className="block truncate font-medium">
          {t.direction === "in" ? "From" : "To"} {t.other_branch}
        </span>
        <span className="block font-mono text-xs text-muted-foreground">{t.reference}</span>
      </span>
      <span className="flex shrink-0 flex-col items-end gap-1">
        <span className="tnum">
          {t.direction === "in" ? "+" : "−"}
          {formatNumber(t.units)} units
        </span>
        <StatusBadge meta={statusMeta(TRANSFER_STATUS, t.status)} />
      </span>
    </li>
  );
}

function chartMarkers(events: DemandEventOut[]): CalendarMarker[] {
  return events
    .filter((e) => Math.abs(e.multiplier - 1) >= CHART_MIN_EFFECT)
    .map((e) => ({
      start: e.start,
      end: e.end,
      kind: e.kind,
      label: `${e.name} ${formatEffect(e.multiplier)}`,
      // Short, and without the effect: the day before a holiday often rises where the
      // holiday falls, and the two sit side by side.
      shortLabel: e.key === "pre_holiday" ? null : e.name.replace(/\s*\(.*\)$/, ""),
    }));
}

function ForecastPanel({ d }: { d: InventoryDetailOut }) {
  const f = d.forecast;
  const missing = f.history.filter((h) => h.units === null).length;
  const tail = f.history.at(-1)?.units === null;
  return (
    <Panel title="Demand forecast" description={`Units a day at ${d.line.branch}: the last ${f.history.length} days, and ${f.days.length} days ahead`}>
      <div className="space-y-3">
        <p className="max-w-[75ch] text-sm leading-relaxed">{f.summary}</p>
        <ForecastChart
          bare
          title=""
          history={f.history.map((h) => ({ date: h.day, units: h.units, stockout: h.stocked_out }))}
          forecast={f.days.map((x) => ({ date: x.day, mean: x.mean, low: x.low, high: x.high }))}
          markers={chartMarkers(f.events)}
        />
        {missing > 0 && (
          <p className="text-xs text-muted-foreground">
            {tail && d.sales_through
              ? `No sales are recorded after ${formatDate(noon(d.sales_through))}. The forecast treats those days as unknown, not as zero.`
              : `${missing} ${missing === 1 ? "day has" : "days have"} no recorded sales. The forecast treats them as unknown, not as zero.`}
          </p>
        )}
        {f.wape_weekly !== null && (
          <p className="text-xs text-muted-foreground">
            Tested on the last 28 days it had not seen, the weekly forecast was off by {formatPercent(f.wape_weekly)}. A larger
            error means more safety stock.
          </p>
        )}
      </div>
    </Panel>
  );
}

export function ProductView({ productId, branchId }: { productId: number; branchId: number }) {
  const detail = useInventoryDetail(productId, branchId);
  if (detail.isPending)
    return (
      <div className="space-y-5">
        <LoadingBlock height={52} />
        <LoadingBlock height={104} />
        <LoadingBlock height={380} />
        <SlowLoadNote />
      </div>
    );
  if (detail.isError)
    return (
      <div className="rounded-xl border bg-card">
        {isNotFound(detail.error) ? (
          <EmptyState icon={PackageSearch} title="No such product at this branch">
            It may have been taken off the list, or it belongs to a branch you cannot see.
          </EmptyState>
        ) : (
          <ErrorState error={detail.error} onRetry={() => void detail.refetch()} />
        )}
      </div>
    );

  const d = detail.data;
  const { line, forecast } = d;
  const today = forecast.days[0].day;
  return (
    <div className="space-y-5">
      <PageHeader
        title={line.product}
        description={`${line.branch} · ${line.generic} · ${line.sku} · costs ${formatETB(d.unit_cost, { cents: true })}, sells at ${formatETB(d.unit_price, { cents: true })} per ${line.unit}`}
        meta={
          <>
            <StatusBadge meta={statusMeta(STOCK_STATUS, line.status)} size="md" />
            <StatusBadge tone="neutral" icon={null} label={`Class ${line.abc}${line.xyz}`} size="md" />
            {line.is_essential && <StatusBadge tone="info" label="Essential medicine" size="md" />}
            {line.is_controlled && <StatusBadge tone="serious" label="Controlled" size="md" />}
          </>
        }
      />
      <KpiGrid>
        <KpiCard
          label="On hand"
          value={formatNumber(line.on_hand)}
          icon={PackageOpen}
          hint={
            [
              line.expected_to_expire > 0 && `${formatNumber(line.expected_to_expire)} likely to expire`,
              line.on_order > 0 && `+${formatNumber(line.on_order)} on order`,
              line.quarantined > 0 && `${formatNumber(line.quarantined)} quarantined`,
            ]
              .filter(Boolean)
              .join(" · ") || "nothing on order"
          }
        />
        <KpiCard
          label="Lasts"
          value={formatCover(line.days_of_cover)}
          icon={CalendarRange}
          hint={line.expected_to_expire > 0 ? "if none expires first" : `at ${formatUnits(line.daily_mean)} units a day`}
        />
        <KpiCard label="Reorder point" value={formatUnits(line.reorder_point)} icon={Gauge} hint={`target ${formatUnits(line.target_stock)}`} />
        <KpiCard
          label="Stockout risk"
          value={formatRisk(line.stockout_risk)}
          icon={ShieldAlert}
          tone={line.stockout_risk >= 0.5 ? "critical" : undefined}
          hint="before a new order arrives"
        />
      </KpiGrid>

      <ForecastPanel d={d} />

      <div className="grid gap-5 lg:grid-cols-2 xl:grid-cols-3">
        <PlanDecision plan={d.plan} />
        <PolicyPanel d={d} />
        <Panel flush title="Orders and transfers" description="Open ones that change this stock" className="lg:col-span-2 xl:col-span-1">
          {d.orders.length + d.transfers.length === 0 ? (
            <EmptyState compact title="Nothing on its way in or out" />
          ) : (
            <ul className="divide-y text-[13px]">
              {d.orders.map((o) => (
                <OrderRow key={o.po_id} o={o} />
              ))}
              {d.transfers.map((t) => (
                <TransferRow key={`${t.transfer_order_id}-${t.direction}`} t={t} />
              ))}
            </ul>
          )}
        </Panel>
      </div>

      <Panel flush title="Batches" description="The batch that expires first is sold first">
        <DataTable
          rows={d.batches}
          columns={BATCH_COLUMNS}
          getRowId={(b) => b.batch_id}
          empty={<EmptyState compact title="No stock at this branch" />}
        />
      </Panel>

      <div className="grid gap-5 lg:grid-cols-2">
        <Panel title="Sales by weekday" description="Against an average day (dashed line)">
          <WeekdayProfile profile={forecast.weekday_profile} />
        </Panel>
        <Panel flush title="Holidays, fasting and weather" description="Learned effect on this product's daily sales">
          <EventList events={forecast.events} today={today} />
        </Panel>
      </div>
    </div>
  );
}
