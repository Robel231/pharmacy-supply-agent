"use client";

import { formatEffect } from "@/lib/format";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** How each weekday sells against an average day (1.0): one bar per day, Monday first. */
export function WeekdayProfile({ profile }: { profile: number[] }) {
  const max = Math.max(...profile, 1);
  return (
    <ul className="grid grid-cols-7" aria-label="Sales by weekday against an average day">
      {profile.map((m, i) => (
        <li key={DAYS[i]} className="flex min-w-0 flex-col items-center gap-1.5">
          <div className="relative flex h-32 w-full items-end justify-center">
            <div
              aria-hidden
              className="w-3/5 max-w-10 rounded-t-[3px] bg-[var(--series-1)]"
              style={{ height: `${(m / max) * 100}%` }}
            />
            {/* the average day; the cells touch, so this reads as one line across the week */}
            <div
              aria-hidden
              className="absolute inset-x-0 border-t border-dashed border-[var(--chart-ink)]"
              style={{ bottom: `${(1 / max) * 100}%` }}
            />
          </div>
          <span className="text-[11px] font-medium tnum">{formatEffect(m)}</span>
          <span className="text-[11px] text-muted-foreground">{DAYS[i]}</span>
        </li>
      ))}
    </ul>
  );
}
