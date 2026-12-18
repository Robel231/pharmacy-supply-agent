"use client";

import { ArrowDown, ArrowUp, ArrowUpDown, Search } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { EmptyState } from "@/components/states";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

export interface Column<T> {
  id: string;
  header: ReactNode;
  cell: (row: T) => ReactNode;
  /** Makes the column sortable. Return null to sort the row last. */
  sortValue?: (row: T) => string | number | null;
  align?: "left" | "right" | "center";
  /** Tailwind width class for the column, e.g. `w-32`. */
  width?: string;
  /** Leave out of the phone card view. */
  hideOnMobile?: boolean;
  /** Shown as the title line of the phone card. One column should set it. */
  primary?: boolean;
  /** Label in the phone card view, when `header` is not plain text. */
  mobileLabel?: string;
}

export type SortState = { id: string; dir: "asc" | "desc" } | null;

export interface DataTableProps<T> {
  rows: T[];
  columns: Column<T>[];
  getRowId: (row: T) => string | number;
  /** Text searched by the filter box; omit to hide the box. */
  filterText?: (row: T) => string;
  filterPlaceholder?: string;
  initialSort?: SortState;
  onRowClick?: (row: T) => void;
  /** Highlights a row, e.g. the one whose detail is open. */
  selectedId?: string | number | null;
  /** Extra controls on the right of the toolbar (filters, buttons). */
  toolbar?: ReactNode;
  /** Scroll height for the sticky header; defaults to the content height. */
  maxHeight?: number | string;
  empty?: ReactNode;
  caption?: string;
  className?: string;
  /** Switch to the card view below this breakpoint. */
  cardsBelow?: "sm" | "md" | "lg";
}

const collator = new Intl.Collator("en", { numeric: true, sensitivity: "base" });

function compare(a: string | number | null, b: string | number | null): number {
  if (a === null && b === null) return 0;
  if (a === null) return 1;
  if (b === null) return -1;
  if (typeof a === "number" && typeof b === "number") return a - b;
  return collator.compare(String(a), String(b));
}

const ALIGN = { left: "text-left", right: "text-right", center: "text-center" } as const;
const TABLE_SHOW = { sm: "hidden sm:block", md: "hidden md:block", lg: "hidden lg:block" } as const;
const CARDS_SHOW = { sm: "sm:hidden", md: "md:hidden", lg: "lg:hidden" } as const;

/**
 * A dense table with click-to-sort headers, a text filter and a sticky header. Below
 * the `cardsBelow` breakpoint each row becomes a card (title + label/value pairs), so
 * nothing scrolls sideways on a phone.
 */
export function DataTable<T>({
  rows,
  columns,
  getRowId,
  filterText,
  filterPlaceholder = "Filter…",
  initialSort = null,
  onRowClick,
  selectedId,
  toolbar,
  maxHeight,
  empty,
  caption,
  className,
  cardsBelow = "md",
}: DataTableProps<T>) {
  const [sort, setSort] = useState<SortState>(initialSort);
  const [query, setQuery] = useState("");

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    let out = q && filterText ? rows.filter((r) => filterText(r).toLowerCase().includes(q)) : rows;
    const col = sort && columns.find((c) => c.id === sort.id);
    if (sort && col?.sortValue) {
      const get = col.sortValue;
      out = [...out].sort((a, b) => {
        const va = get(a);
        const vb = get(b);
        // nulls stay last in both directions
        if (va === null || vb === null) return compare(va, vb);
        return sort.dir === "asc" ? compare(va, vb) : compare(vb, va);
      });
    }
    return out;
  }, [rows, query, filterText, sort, columns]);

  const toggleSort = (id: string) =>
    setSort((s) => (s?.id !== id ? { id, dir: "asc" } : s.dir === "asc" ? { id, dir: "desc" } : null));

  const primary = columns.find((c) => c.primary) ?? columns[0];
  const rest = columns.filter((c) => c !== primary && !c.hideOnMobile);
  const showToolbar = Boolean(filterText || toolbar);
  const noRows = visible.length === 0;

  return (
    <div className={cn("flex min-w-0 flex-col", className)}>
      {showToolbar && (
        <div className="flex flex-wrap items-center gap-2 border-b px-3 py-2.5">
          {filterText && (
            <div className="relative min-w-40 flex-1 sm:max-w-72">
              <Search aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={filterPlaceholder}
                aria-label={filterPlaceholder}
                className="h-8 pl-8 text-[13px]"
              />
            </div>
          )}
          {toolbar && <div className="ml-auto flex flex-wrap items-center gap-2">{toolbar}</div>}
          {filterText && query && (
            <span className="w-full text-xs text-muted-foreground tnum sm:w-auto">
              {visible.length} of {rows.length}
            </span>
          )}
        </div>
      )}

      {noRows ? (
        (empty ?? <EmptyState compact title={query ? "No rows match the filter" : "Nothing here yet"} />)
      ) : (
        <>
          <div
            className={cn("relative overflow-auto scrollbar-thin", TABLE_SHOW[cardsBelow])}
            style={maxHeight ? { maxHeight } : undefined}
          >
            <table className="w-full caption-bottom border-separate border-spacing-0 text-[13px]">
              {caption && <caption className="sr-only">{caption}</caption>}
              <thead>
                <tr>
                  {columns.map((c) => {
                    const active = sort?.id === c.id;
                    const SortIcon = !active ? ArrowUpDown : sort.dir === "asc" ? ArrowUp : ArrowDown;
                    return (
                      <th
                        key={c.id}
                        scope="col"
                        aria-sort={active ? (sort.dir === "asc" ? "ascending" : "descending") : undefined}
                        className={cn(
                          "sticky top-0 z-10 h-9 border-b bg-subtle/95 px-3 text-xs font-medium whitespace-nowrap text-muted-foreground backdrop-blur",
                          ALIGN[c.align ?? "left"],
                          c.width,
                        )}
                      >
                        {c.sortValue ? (
                          <button
                            type="button"
                            onClick={() => toggleSort(c.id)}
                            className={cn(
                              "-mx-1 inline-flex items-center gap-1 rounded px-1 py-0.5 hover:text-foreground",
                              active && "text-foreground",
                              c.align === "right" && "flex-row-reverse",
                            )}
                          >
                            {c.header}
                            <SortIcon aria-hidden className={cn("size-3", !active && "opacity-40")} />
                          </button>
                        ) : (
                          c.header
                        )}
                      </th>
                    );
                  })}
                </tr>
              </thead>
              <tbody>
                {visible.map((row) => {
                  const id = getRowId(row);
                  return (
                    <tr
                      key={id}
                      onClick={onRowClick ? () => onRowClick(row) : undefined}
                      onKeyDown={
                        onRowClick
                          ? (e) => {
                              if (e.key === "Enter" || e.key === " ") {
                                e.preventDefault();
                                onRowClick(row);
                              }
                            }
                          : undefined
                      }
                      tabIndex={onRowClick ? 0 : undefined}
                      aria-selected={selectedId === id || undefined}
                      className={cn(
                        "group transition-colors",
                        onRowClick && "cursor-pointer hover:bg-muted/50 focus-visible:bg-muted/60 focus-visible:outline-none",
                        selectedId === id && "bg-primary/5",
                      )}
                    >
                      {columns.map((c) => (
                        <td
                          key={c.id}
                          className={cn("h-10 border-b px-3 align-middle group-last:border-b-0", ALIGN[c.align ?? "left"], c.align === "right" && "tnum")}
                        >
                          {c.cell(row)}
                        </td>
                      ))}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <ul className={cn("divide-y", CARDS_SHOW[cardsBelow])}>
            {visible.map((row) => {
              const id = getRowId(row);
              const body = (
                <>
                  <div className="text-sm font-medium">{primary.cell(row)}</div>
                  {rest.length > 0 && (
                    <dl className="mt-1.5 grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs">
                      {rest.map((c) => (
                        <div key={c.id} className="min-w-0">
                          <dt className="text-muted-foreground">
                            {c.mobileLabel ?? (typeof c.header === "string" ? c.header : c.id)}
                          </dt>
                          <dd className="mt-0.5 truncate tnum">{c.cell(row)}</dd>
                        </div>
                      ))}
                    </dl>
                  )}
                </>
              );
              return (
                <li key={id} className={cn(selectedId === id && "bg-primary/5")}>
                  {onRowClick ? (
                    <button type="button" onClick={() => onRowClick(row)} className="block w-full px-4 py-3 text-left active:bg-muted/60">
                      {body}
                    </button>
                  ) : (
                    <div className="px-4 py-3">{body}</div>
                  )}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </div>
  );
}
