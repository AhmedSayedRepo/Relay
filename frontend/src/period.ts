import { useCallback, useState, useSyncExternalStore } from "react";
import { cairoDate } from "./hooks";

/** A shift as the server sends it. */
/** A closed shift's confirmed receipts: how many and money per currency. */
export type ShiftTotals = { count: number; money: Record<string, string> };
/** Set when a shift's numbers changed after it closed. */
export type ShiftAdjusted = { before: ShiftTotals; after: ShiftTotals; at: string; emailed: boolean };
export type Shift = { id: string; day: string; number: number; opened_at: string; closed_at: string | null; note: string | null; open: boolean; adjusted?: ShiftAdjusted | null };

/**
 * What every page with a list shows, shared between pages: nothing chosen
 * (the open shift), one shift, one whole day, or a range of days. Choosing a
 * shift on the dashboard and opening "Confirmed" shows that same shift.
 */
export type Period = null | { kind: "shift"; shift: Shift } | { kind: "day"; day: string } | { kind: "range"; from: string; to: string };

/** Query parameters for a Cairo period. */
export type RangeParams = { date_from: string; date_to: string; time_from: string; time_to: string };

/** Kept with the other filters, so signing in or out starts fresh. */
const KEY = "relay.filters.period";
type Stored = { period: Period; open: Shift | null };
const EMPTY: Stored = { period: null, open: null };
const listeners = new Set<() => void>();
let cachedRaw: string | null = null;
let cached: Stored = EMPTY;

export const validShift = (shift: unknown): shift is Shift => typeof shift === "object" && shift !== null && typeof (shift as Shift).id === "string" && typeof (shift as Shift).day === "string" && typeof (shift as Shift).opened_at === "string" && !Number.isNaN(Date.parse((shift as Shift).opened_at)) && ((shift as Shift).closed_at === null || !Number.isNaN(Date.parse(String((shift as Shift).closed_at))));
const isDay = (value: unknown): value is string => typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value);

function validPeriod(value: unknown): Period {
  if (typeof value !== "object" || value === null) return null;
  const period = value as { kind?: unknown; shift?: unknown; day?: unknown; from?: unknown; to?: unknown };
  if (period.kind === "shift" && validShift(period.shift)) return { kind: "shift", shift: period.shift };
  if (period.kind === "day" && isDay(period.day)) return { kind: "day", day: period.day };
  if (period.kind === "range" && isDay(period.from) && isDay(period.to)) return period.from <= period.to ? { kind: "range", from: period.from, to: period.to } : { kind: "range", from: period.to, to: period.from };
  return null;
}

function snapshot(): Stored {
  let raw: string | null = null;
  try { raw = window.sessionStorage.getItem(KEY); } catch { /* storage off: memory only */ }
  if (raw === cachedRaw) return cached;
  cachedRaw = raw;
  try {
    const parsed = raw ? JSON.parse(raw) as { period?: unknown; open?: unknown } : {};
    cached = { period: validPeriod(parsed.period), open: validShift(parsed.open) ? parsed.open : null };
  } catch { cached = EMPTY; }
  return cached;
}

function write(next: Stored) {
  const raw = JSON.stringify(next);
  try { window.sessionStorage.setItem(KEY, raw); } catch { /* storage off */ }
  cachedRaw = raw; cached = next;
  listeners.forEach((listener) => listener());
}

const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };

/** YYYY-MM-DD plus or minus whole days. */
export function addDays(iso: string, days: number) { const day = new Date(iso + "T12:00:00Z"); day.setUTCDate(day.getUTCDate() + days); return day.toISOString().slice(0, 10); }

/** Cairo date (YYYY-MM-DD) and time (HH:MM) of a moment. */
export function cairoParts(moment: Date): [string, string] {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Cairo", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(moment);
  const get = (type: string) => parts.find((part) => part.type === type)?.value ?? "";
  return [`${get("year")}-${get("month")}-${get("day")}`, `${get("hour")}:${get("minute")}`];
}

/** A shift as a Cairo period. An open shift runs to the end of today. */
export function shiftBounds(shift: Shift): RangeParams {
  const [from, timeFrom] = cairoParts(new Date(shift.opened_at));
  if (!shift.closed_at) return { date_from: from, date_to: cairoDate(), time_from: timeFrom, time_to: "23:59" };
  const [to, timeTo] = cairoParts(new Date(new Date(shift.closed_at).getTime() - 60000));
  return { date_from: from, date_to: to, time_from: timeFrom, time_to: timeTo };
}

/** The Cairo period a choice covers. With nothing chosen: the open shift, or today until it is known. */
export function periodRange(period: Period, open: Shift | null): RangeParams {
  if (period?.kind === "shift") return shiftBounds(period.shift);
  if (period?.kind === "day") return { date_from: period.day, date_to: period.day, time_from: "00:00", time_to: "23:59" };
  if (period?.kind === "range") return { date_from: period.from, date_to: period.to, time_from: "00:00", time_to: "23:59" };
  if (open) return shiftBounds(open);
  const today = cairoDate();
  return { date_from: today, date_to: today, time_from: "00:00", time_to: "23:59" };
}

/** The shared period, the open shift as last seen, and the query parameters they make. */
export function usePeriod() {
  const stored = useSyncExternalStore(subscribe, snapshot, snapshot);
  const setPeriod = useCallback((period: Period) => write({ ...snapshot(), period }), []);
  const setOpen = useCallback((open: Shift | null) => { const current = snapshot(); if (JSON.stringify(current.open) !== JSON.stringify(open)) write({ ...current, open }); }, []);
  const range = periodRange(stored.period, stored.open);
  return { period: stored.period, open: stored.open, setPeriod, setOpen, range, key: `${range.date_from} ${range.time_from} ${range.date_to} ${range.time_to}` };
}

/** Runs when the shown period changes (not on the first render), e.g. to go
 * back to the first page of a list. It only sets the calling page's own state. */
export function useOnPeriodChange(key: string, changed: () => void) {
  const [seen, setSeen] = useState(key);
  if (seen !== key) { setSeen(key); changed(); }
}
