"use client";

import { ChevronLeft, ChevronRight, PackageSearch, Search } from "lucide-react";
import { useRouter } from "next/navigation";
import { memo, useEffect, useRef, useState, type ReactNode } from "react";
import { type Column, DataTable } from "@/components/data-table";
import { Panel } from "@/components/page";
import { EmptyState, ErrorState, LoadingRows } from "@/components/states";
import { StatusBadge, TONE_DOT } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { type AbcClass, INVENTORY_PAGE_SIZE, useInventory } from "@/lib/api/inventory";
import type { InventoryLineOut, InventoryPageOut } from "@/lib/api/types";
import { useBranch } from "@/lib/branch";
import { daysUntil, formatDate, formatDayShort, formatETB, formatNumber, formatUnits } from "@/lib/format";
import { STOCK_STATUS, statusMeta, type StockStatus, type Tone } from "@/lib/status";
import { cn } from "@/lib/utils";
import { rememberListSearch, useListParams } from "./list-params";
import { formatCover, formatRisk } from "./words";

const EXPIRY_SOON_DAYS = 90;

const COLUMNS: Column<InventoryLineOut>[] = [
  {
    id: "product",
    header: "Product",
    primary: true,
    cell: (l) => (
      <div className="min-w-0 md:max-w-[34ch]">
        <div className="truncate font-medium" title={l.product}>
          {l.product}
        </div>
        <div className="truncate text-xs font-normal text-muted-foreground">
          {l.branch} · class {l.abc}
          {l.xyz}
          {l.is_essential && " · essential"}
          {l.is_controlled && " · controlled"}
        </div>
      </div>
    ),
  },
  {
    id: "status",
    header: "Status",
    cell: (l) => <StatusBadge meta={statusMeta(STOCK_STATUS, l.status)} />,
  },
  {
    id: "risk",
    header: "Stockout risk",
    align: "right",
    cell: (l) => (
      <span
        className={cn(l.stockout_risk >= 0.5 && "font-medium text-critical-ink")}
        title="Chance of running out before an order placed today arrives"
      >
        {formatRisk(l.stockout_risk)}
      </span>
    ),
  },
  {
    id: "on_hand",
    header: "On hand",
    align: "right",
    cell: (l) => (
      <div className="whitespace-nowrap">
        <span className="font-medium">{formatNumber(l.on_hand)}</span>
        {l.on_order > 0 && <div className="text-xs text-muted-foreground">+{formatNumber(l.on_order)} on order</div>}
        {l.expected_to_expire > 0 && (
          <div className="text-xs text-serious-ink">{formatNumber(l.expected_to_expire)} likely to expire</div>
        )}
        {l.quarantined > 0 &&<div className="text-xs text-serious-ink">{formatNumber(l.quarantined)} quarantined</div>}
      </div>
    ),
  },
  {
    id: "cover",
    header: "Lasts",
    align: "right",
    cell: (l) => (
      <div className="whitespace-nowrap">
        {formatCover(l.days_of_cover)}
        {l.daily_mean > 0 && <div className="text-xs text-muted-foreground">sells {formatUnits(l.daily_mean)} a day</div>}
      </div>
    ),
  },
  {
    id: "reorder",
    header: "Reorder at / target",
    align: "right",
    cell: (l) => (
      <span className="whitespace-nowrap">
        {formatUnits(l.reorder_point)} <span className="text-muted-foreground">/ {formatUnits(l.target_stock)}</span>
      </span>
    ),
  },
  {
    id: "expiry",
    header: "Nearest expiry",
    cell: (l) => {
      if (!l.nearest_expiry) return <span className="text-muted-foreground">No stock</span>;
      const left = daysUntil(`${l.nearest_expiry}T00:00:00+03:00`);
      return (
        <div className="whitespace-nowrap">
          {formatDate(l.nearest_expiry)}
          {left <= EXPIRY_SOON_DAYS && <div className="text-xs text-serious-ink">{formatNumber(left)} days left</div>}
        </div>
      );
    },
  },
  {
    id: "value",
    header: "Stock value",
    align: "right",
    hideOnMobile: true,
    cell: (l) => <span className="whitespace-nowrap">{formatETB(l.stock_value)}</span>,
  },
];

function FilterChip({
  active,
  onClick,
  tone,
  count,
  children,
}: {
  active: boolean;
  onClick: () => void;
  tone?: Tone;
  count: number | null;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={cn(
        "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-[13px] whitespace-nowrap transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring",
        active ? "border-primary/40 bg-primary/10 font-medium" : "bg-card hover:bg-muted",
      )}
    >
      {tone && <span aria-hidden className={cn("size-2 rounded-full", TONE_DOT[tone])} />}
      {children}
      <span className="text-muted-foreground tnum">{count === null ? "–" : formatNumber(count)}</span>
    </button>
  );
}

function StatusChips({
  page,
  status,
  onChange,
}: {
  page: InventoryPageOut | undefined;
  status: StockStatus | null;
  onChange: (s: StockStatus | null) => void;
}) {
  const counts = page?.counts;
  const all = counts ? Object.values(counts).reduce((a, b) => a + b, 0) : null;
  return (
    <div className="flex flex-wrap gap-2" role="group" aria-label="Filter by stock status">
      <FilterChip active={status === null} onClick={() => onChange(null)} count={all}>
        All
      </FilterChip>
      {(Object.keys(STOCK_STATUS) as StockStatus[]).map((s) => (
        <FilterChip
          key={s}
          active={status === s}
          onClick={() => onChange(status === s ? null : s)}
          tone={STOCK_STATUS[s].tone}
          count={counts ? counts[s] : null}
        >
          {STOCK_STATUS[s].label}
        </FilterChip>
      ))}
    </div>
  );
}

/** A search box that tells the page about a pause in typing, not about every key. */
function SearchBox({ value, onCommit }: { value: string; onCommit: (q: string) => void }) {
  const [text, setText] = useState(value);
  const [seen, setSeen] = useState(value);
  const [sent, setSent] = useState(value);
  if (value !== seen) {
    setSeen(value);
    // our own search coming back must not overwrite what was typed since; a change from
    // outside ("Clear filters") must
    if (value !== sent) {
      setSent(value);
      setText(value);
    }
  }
  useEffect(() => {
    const q = text.trim();
    if (q === sent) return;
    const t = setTimeout(() => {
      setSent(q);
      onCommit(q);
    }, 250);
    return () => clearTimeout(t);
  }, [text, sent, onCommit]);

  return (
    <div className="relative min-w-0 flex-1 sm:max-w-72">
      <Search aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
      <Input
        type="search"
        value={text}
        maxLength={100}
        onChange={(e) => setText(e.target.value)}
        placeholder="Search name, ingredient or SKU…"
        aria-label="Search products"
        className="h-8 pl-8 text-[13px]"
      />
    </div>
  );
}

function ClassFilter({ value, onChange }: { value: AbcClass | null; onChange: (c: AbcClass | null) => void }) {
  const options: { key: AbcClass | null; label: string }[] = [
    { key: null, label: "All" },
    { key: "A", label: "A" },
    { key: "B", label: "B" },
    { key: "C", label: "C" },
  ];
  return (
    <div
      className="flex h-8 shrink-0 items-center rounded-lg border p-0.5 text-[13px]"
      role="group"
      aria-label="Filter by ABC class"
      title="A: the few products that earn most of the sales. C: the many that earn little."
    >
      <span className="hidden px-2 text-xs text-muted-foreground sm:inline">Class</span>
      {options.map((o) => (
        <button
          key={o.label}
          type="button"
          aria-pressed={value === o.key}
          aria-label={o.key ? `Class ${o.key}` : "All classes"}
          onClick={() => onChange(o.key)}
          className={cn(
            "h-full min-w-7 rounded-md px-2 outline-none focus-visible:ring-2 focus-visible:ring-ring",
            value === o.key ? "bg-muted font-medium" : "text-muted-foreground hover:text-foreground",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

function Pager({ page, total, shown, onPage }: { page: number; total: number; shown: number; onPage: (p: number) => void }) {
  const first = (page - 1) * INVENTORY_PAGE_SIZE + 1;
  const pages = Math.max(1, Math.ceil(total / INVENTORY_PAGE_SIZE));
  return (
    <div className="flex items-center justify-between gap-3">
      <span className="tnum">
        {formatNumber(first)}–{formatNumber(first + shown - 1)} of {formatNumber(total)}
      </span>
      {pages > 1 && (
        <div className="flex items-center gap-1.5">
          <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => onPage(page - 1)}>
            <ChevronLeft /> Previous
          </Button>
          <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => onPage(page + 1)}>
            Next <ChevronRight />
          </Button>
        </div>
      )}
    </div>
  );
}

/** After a few seconds of loading, say why: the day's first visit may have to forecast. */
export function SlowLoadNote() {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setSlow(true), 4_000);
    return () => clearTimeout(t);
  }, []);
  if (!slow) return null;
  return (
    <p role="status" className="px-4 pb-4 text-xs text-muted-foreground">
      Forecasting every product because no recent morning plan has done it yet. This takes up to a minute, once.
    </p>
  );
}

/** Memoised: typing in the search box or pressing a chip must not redraw 50 rows. */
const StockTable = memo(function StockTable({ rows }: { rows: InventoryLineOut[] }) {
  const router = useRouter();
  return (
    <DataTable
      rows={rows}
      columns={COLUMNS}
      getRowId={(l) => `${l.product_id}-${l.branch_id}`}
      onRowClick={(l) => {
        rememberListSearch();
        router.push(`/inventory/${l.product_id}/${l.branch_id}`);
      }}
      caption="Stock per product and branch, likeliest stockout first"
    />
  );
});

export function InventoryView() {
  const { scope } = useBranch();
  const [params, update] = useListParams();
  const inventory = useInventory({ branch: scope, ...params });
  const top = useRef<HTMLDivElement>(null);
  const data = inventory.data;

  const goTo = (page: number) => {
    update({ page });
    top.current?.scrollIntoView({ block: "start" });
  };
  const filtered = Boolean(params.q || params.abc || params.status);

  return (
    <div ref={top} className="scroll-mt-20 space-y-4">
      <StatusChips page={data} status={params.status} onChange={(status) => update({ status })} />
      <Panel
        flush
        footer={
          data && data.rows.length > 0 ? (
            <Pager page={params.page} total={data.total} shown={data.rows.length} onPage={goTo} />
          ) : undefined
        }
      >
        <div className="flex flex-wrap items-center gap-2 border-b px-3 py-2.5">
          <SearchBox value={params.q} onCommit={(q) => update({ q })} />
          <ClassFilter value={params.abc} onChange={(abc) => update({ abc })} />
          {data && (
            <p className="w-full text-xs text-muted-foreground lg:ml-auto lg:w-auto">
              {formatETB(data.stock_value)} of stock at cost · forecast of {formatDayShort(data.forecast_as_of)}
              {data.sales_through && ` · sales recorded to ${formatDayShort(data.sales_through)}`}
            </p>
          )}
        </div>
        {inventory.isPending ? (
          <>
            <LoadingRows rows={10} />
            <SlowLoadNote />
          </>
        ) : inventory.isError ? (
          <ErrorState error={inventory.error} onRetry={() => void inventory.refetch()} />
        ) : (
          <div
            aria-busy={inventory.isPlaceholderData || undefined}
            className={cn("transition-opacity", inventory.isPlaceholderData && "opacity-60")}
          >
            {inventory.data.rows.length > 0 ? (
              <StockTable rows={inventory.data.rows} />
            ) : inventory.data.total > 0 ? (
              <EmptyState
                icon={PackageSearch}
                title="No more products on this page"
                action={
                  <Button variant="outline" size="sm" onClick={() => goTo(1)}>
                    Back to the first page
                  </Button>
                }
              />
            ) : (
              <EmptyState
                icon={PackageSearch}
                title={filtered ? "No products match these filters" : "No active products"}
                action={
                  filtered ? (
                    <Button variant="outline" size="sm" onClick={() => update({ q: "", abc: null, status: null })}>
                      Clear filters
                    </Button>
                  ) : undefined
                }
              />
            )}
          </div>
        )}
      </Panel>
    </div>
  );
}
