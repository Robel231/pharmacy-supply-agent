/**
 * How often to poll. Quickly while a supplier's reply can arrive at any moment, slowly
 * otherwise. TanStack Query pauses polling while the tab is hidden.
 */
import type { OrderOut, RFQOut } from "./types";

const FAST_MS = 4_000;
const SLOW_MS = 30_000;
/** A supplier that stays silent for this long is not worth a request every few seconds. */
const LIVELY_MS = 10 * 60_000;

/** When this exact answer was first seen. The query cache keeps the same object while nothing changes. */
const firstSeen = new WeakMap<object, number>();

function unchangedFor(data: object): number {
  const now = Date.now();
  const since = firstSeen.get(data) ?? now;
  firstSeen.set(data, since);
  return now - since;
}

/** We wrote to the supplier and it has not answered yet. */
export function rfqWaiting(r: Pick<RFQOut, "status">): boolean {
  return r.status === "sent" || r.status === "countered";
}

export function orderWaiting(o: Pick<OrderOut, "status">): boolean {
  return o.status === "approved" || o.status === "sent";
}

/** The `refetchInterval` for data that may be waiting on a supplier. */
export function pace<T extends object>(data: T | undefined, waiting: (data: T) => boolean): number {
  return data && waiting(data) && unchangedFor(data) < LIVELY_MS ? FAST_MS : SLOW_MS;
}
