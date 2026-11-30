import * as Dialog from "@radix-ui/react-dialog";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, query } from "./api";
import { Icon } from "./components/Brand";
import { useToast } from "./components/Feedback";
import { cairoDate, useApi } from "./hooks";
import { formatMessage, useI18n } from "./i18n";
import { can, useRole } from "./role";

export type Shift = { id: string; day: string; number: number; opened_at: string; closed_at: string | null; note: string | null; open: boolean };
type ShiftList = { items: Shift[]; open: Shift };

/** Cairo date (YYYY-MM-DD) and time (HH:MM) of a moment. */
export function cairoParts(moment: Date): [string, string] {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Cairo", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(moment);
  const get = (type: string) => parts.find((part) => part.type === type)?.value ?? "";
  return [`${get("year")}-${get("month")}-${get("day")}`, `${get("hour")}:${get("minute")}`];
}

export const validShift = (shift: unknown): shift is Shift => typeof shift === "object" && shift !== null && typeof (shift as Shift).id === "string" && typeof (shift as Shift).day === "string" && typeof (shift as Shift).opened_at === "string" && !Number.isNaN(Date.parse((shift as Shift).opened_at)) && ((shift as Shift).closed_at === null || !Number.isNaN(Date.parse(String((shift as Shift).closed_at))));

/** A shift as a Cairo period: [from day, to day, from time, to time]. An open shift runs to the end of today. */
export function shiftBounds(shift: Shift): [string, string, string, string] {
  const [from, timeFrom] = cairoParts(new Date(shift.opened_at));
  if (!shift.closed_at) return [from, cairoDate(), timeFrom, "23:59"];
  const [to, timeTo] = cairoParts(new Date(new Date(shift.closed_at).getTime() - 60000));
  return [from, to, timeFrom, timeTo];
}

/** YYYY-MM-DD plus or minus whole days. */
function addDays(iso: string, days: number) { const day = new Date(iso + "T12:00:00Z"); day.setUTCDate(day.getUTCDate() + days); return day.toISOString().slice(0, 10); }

/** How many days the bar shows before "Older shifts". */
const WEEK = 7;

/**
 * The dashboard's only period control: the shifts of the last week, newest
 * first and grouped by day, the open one first and chosen by default. Older
 * shifts are one tap away in a month calendar.
 */
export function ShiftBar({ token, chosen, choose, onActive, actions }: { token: string; chosen: Shift | null; choose: (shift: Shift | null) => void; onActive: (shift: Shift | null | undefined) => void; actions?: ReactNode }) {
  const { locale, messages: m } = useI18n(); const s = m.shifts; const d = m.dashboard; const role = useRole(); const toast = useToast();
  const tag = locale === "ar" ? "ar-EG" : "en-GB";
  const today = cairoDate();
  const week = useApi<ShiftList>("/shifts" + query({ date_from: addDays(today, 1 - WEEK), date_to: today }), token, true);
  const listed = useMemo(() => {
    const items = week.data && Array.isArray(week.data.items) ? week.data.items.filter(validShift) : [];
    const open = week.data && validShift(week.data.open) ? week.data.open : null;
    const all = open && !items.some((item) => item.id === open.id) ? [open, ...items] : items;
    // A shift closed the minute it opened covers nothing: leave it out.
    return all.filter((shift) => !shift.closed_at || shift.closed_at > shift.opened_at).sort((a, b) => b.opened_at.localeCompare(a.opened_at));
  }, [week.data]);
  const open = listed.find((shift) => !shift.closed_at) ?? null;
  // Nothing chosen means "the open shift"; a chosen shift is refreshed from the list (it may have closed since).
  const active = (chosen && (listed.find((shift) => shift.id === chosen.id) ?? chosen)) ?? open;
  const older = active !== null && !listed.some((shift) => shift.id === active.id) ? active : null;
  const groups = useMemo(() => {
    const byDay = new Map<string, Shift[]>();
    for (const shift of [...listed, ...(older ? [older] : [])]) byDay.set(shift.day, [...(byDay.get(shift.day) ?? []), shift]);
    return [...byDay.entries()];
  }, [listed, older]);
  const dayName = (iso: string, long = true) => new Date(iso + "T12:00:00Z").toLocaleDateString(tag, { weekday: "long", day: "numeric", month: long ? "long" : "numeric", timeZone: "UTC" });
  const dayTitle = (iso: string) => iso === today ? `${d.today} · ${dayName(iso)}` : iso === addDays(today, -1) ? `${d.yesterday} · ${dayName(iso)}` : dayName(iso);
  const clock = (iso: string) => new Date(iso).toLocaleTimeString(tag, { hour: "numeric", minute: "2-digit", timeZone: "Africa/Cairo" });
  const weekday = (iso: string) => new Date(cairoParts(new Date(iso))[0] + "T12:00:00Z").toLocaleDateString(tag, { weekday: "short", timeZone: "UTC" });
  /** "4:00 PM – 10:00 PM"; the end gets its weekday when it is on another day; "From 4:00 PM · Still open". */
  const when = (shift: Shift) => {
    if (!shift.closed_at) return `${s.started} ${clock(shift.opened_at)} · ${s.stillOpen}`;
    const nextDay = cairoParts(new Date(shift.closed_at))[0] !== shift.day;
    return `${clock(shift.opened_at)} – ${nextDay ? weekday(shift.closed_at) + " " : ""}${clock(shift.closed_at)}`;
  };
  const number = (value: number) => new Intl.NumberFormat(tag).format(value);
  const [busy, setBusy] = useState(false);
  async function closeShift() {
    if (!open) return; setBusy(true);
    try {
      await api<{ opened?: Shift }>("/shifts/close", token, { method: "POST", body: JSON.stringify({ note: null, language: locale }) });
      toast(formatMessage(s.closed, { number: number(open.number) }));
      choose(null); week.reload();
    } catch (caught) { toast(caught instanceof Error ? (caught.message === "shift_just_opened" ? s.justOpened : caught.message) : s.failed, true); }
    finally { setBusy(false); }
  }
  // The dashboard counts the active shift's period; same shift and same end, same numbers.
  // Undefined until the shifts load; null when there are none (or they failed): the dashboard then shows today.
  const loaded = week.data !== null || week.error !== "";
  const activeKey = !loaded ? "…" : active ? active.id + (active.closed_at ?? "") : "";
  useEffect(() => { onActive(loaded ? active : undefined); }, [activeKey]); // eslint-disable-line react-hooks/exhaustive-deps
  // Keep the chosen shift in view.
  const strip = useRef<HTMLDivElement>(null);
  useEffect(() => { strip.current?.querySelector<HTMLElement>(".shift-card.active")?.scrollIntoView?.({ block: "nearest", inline: "nearest" }); }, [active?.id, groups.length]);
  const card = (shift: Shift) => {
    const on = shift.id === active?.id;
    return <button key={shift.id} type="button" className={"shift-card" + (on ? " active" : "") + (shift.closed_at ? " closed" : " live")} aria-pressed={on} title={shift.note ?? undefined} onClick={() => choose(shift.closed_at ? shift : null)}>
      <span className="shift-name">{!shift.closed_at && <span className="live-dot" role="img" aria-label={s.open} title={s.open} />}{formatMessage(s.label, { number: number(shift.number) })}</span>
      <small className="shift-when">{when(shift)}</small>{shift.closed_at && <span className="shift-stamp" aria-hidden="true">{s.stamp}</span>}</button>;
  };
  return <div className="shift-bar">
    <div className="shift-bar-head"><h2>{s.title}</h2>{groups.length > 1 && <span className="hint">{s.swipeHint}</span>}</div>
    <div className="shift-strip by-day" role="group" aria-label={s.title} ref={strip}>
      {groups.map(([day, shifts]) => <div key={day} className="shift-day"><span className="shift-day-title">{dayTitle(day)}</span><div className="shift-day-cards">{shifts.map(card)}</div></div>)}
      <OlderShifts token={token} tag={tag} today={today} firstShown={addDays(today, 1 - WEEK)} pick={(shift) => choose(shift)} card={(shift, pick) => <button key={shift.id} type="button" className={"shift-card" + (shift.closed_at ? " closed" : " live")} onClick={pick}><span className="shift-name">{formatMessage(s.label, { number: number(shift.number) })}</span><small className="shift-when">{when(shift)}</small>{shift.closed_at && <span className="shift-stamp" aria-hidden="true">{s.stamp}</span>}</button>} />
    </div>
    {active && <div className="shift-chosen">
      <p><span className="muted">{s.showing}</span> <strong>{formatMessage(s.label, { number: number(active.number) })}</strong> · {dayTitle(active.day)} · {when(active)}</p>
      <div className="shift-actions">{can(role, "action.close_shift") && open && active.id === open.id && <button type="button" className="close-shift" disabled={busy} onClick={() => void closeShift()}><Icon name="logout" size={16} />{busy ? s.closing : formatMessage(s.close, { number: number(open.number) })}</button>}{actions}</div>
    </div>}
  </div>;
}

/** "Older shifts": opens a month calendar of the days with shifts. */
function OlderShifts(props: { token: string; tag: string; today: string; firstShown: string; pick: (shift: Shift) => void; card: (shift: Shift, pick: () => void) => ReactNode }) {
  const { messages: m } = useI18n(); const s = m.shifts;
  const [isOpen, setOpen] = useState(false);
  return <Dialog.Root open={isOpen} onOpenChange={setOpen}>
    <Dialog.Trigger asChild><button type="button" className="older-shifts"><span className="older-icon" aria-hidden="true"><Icon name="calendar" size={18} /></span><span className="older-text"><strong>{s.older}</strong><small>{s.olderHint}</small></span></button></Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className="dialog-overlay sheet-overlay" />
      <Dialog.Content className="dialog shift-sheet" aria-describedby={undefined}>
        <div className="dialog-heading"><Dialog.Title>{s.older}</Dialog.Title><Dialog.Close asChild><button className="icon-button" type="button" aria-label={m.common.close}><Icon name="close" /></button></Dialog.Close></div>
        <MonthOfShifts {...props} pick={(shift) => { props.pick(shift); setOpen(false); }} />
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}

/** A month: days with shifts carry a dot and can be chosen; the chosen day's shifts appear under it. */
function MonthOfShifts({ token, tag, today, firstShown, pick, card }: { token: string; tag: string; today: string; firstShown: string; pick: (shift: Shift) => void; card: (shift: Shift, pick: () => void) => ReactNode }) {
  const { messages: m } = useI18n(); const s = m.shifts;
  // ‹ and › are mirrored in Arabic by the text direction itself: "back" points right there.
  const [back, forward] = ["‹", "›"];
  // Opens on the month just before what the bar already shows.
  const [month, setMonth] = useState(() => addDays(firstShown, -1).slice(0, 7));
  const [day, setDay] = useState<string | null>(null);
  const first = month + "-01";
  const next = (() => { const value = new Date(first + "T12:00:00Z"); value.setUTCMonth(value.getUTCMonth() + 1); return value.toISOString().slice(0, 10); })();
  const last = addDays(next, -1);
  const { data, loading } = useApi<ShiftList>("/shifts" + query({ date_from: first, date_to: last > today ? today : last }), token);
  const shifts = data && Array.isArray(data.items) ? data.items.filter(validShift).filter((shift) => !shift.closed_at || shift.closed_at > shift.opened_at) : [];
  const withShifts = new Set(shifts.map((shift) => shift.day));
  const ofDay = shifts.filter((shift) => shift.day === day).sort((a, b) => a.opened_at.localeCompare(b.opened_at));
  // Weeks start on Saturday, as in Egypt.
  const lead = (new Date(first + "T12:00:00Z").getUTCDay() + 1) % 7;
  const days = Array.from({ length: Number(last.slice(8)) }, (_, index) => addDays(first, index));
  const weekdays = Array.from({ length: 7 }, (_, index) => new Date(Date.UTC(2026, 10, 28 + index, 12)).toLocaleDateString(tag, { weekday: "narrow", timeZone: "UTC" }));
  const monthName = new Date(first + "T12:00:00Z").toLocaleDateString(tag, { month: "long", year: "numeric", timeZone: "UTC" });
  const move = (by: number) => { const value = new Date(first + "T12:00:00Z"); value.setUTCMonth(value.getUTCMonth() + by); setMonth(value.toISOString().slice(0, 7)); setDay(null); };
  const dayLabel = (iso: string) => new Date(iso + "T12:00:00Z").toLocaleDateString(tag, { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });
  return <>
    <div className="month-nav"><button type="button" className="icon-button" aria-label={s.previousMonth} onClick={() => move(-1)}><span aria-hidden="true">{back}</span></button><strong>{monthName}</strong><button type="button" className="icon-button" aria-label={s.nextMonth} disabled={next > today} onClick={() => move(1)}><span aria-hidden="true">{forward}</span></button></div>
    <div className="month-grid" aria-busy={loading}>
      {weekdays.map((name, index) => <span key={"h" + index} className="weekday" aria-hidden="true">{name}</span>)}
      {Array.from({ length: lead }, (_, index) => <span key={"e" + index} />)}
      {days.map((iso) => { const has = withShifts.has(iso); return <button key={iso} type="button" className={"month-day" + (has ? " has" : "") + (iso === day ? " chosen" : "") + (iso === today ? " today" : "")} disabled={!has} aria-pressed={iso === day} aria-label={dayLabel(iso)} onClick={() => setDay(iso)}>{new Intl.NumberFormat(tag).format(Number(iso.slice(8)))}</button>; })}
    </div>
    <div className="sheet-shifts">{day ? <><p className="muted">{formatMessage(s.ofDay, { day: dayLabel(day) })}</p><div className="shift-day-cards">{ofDay.map((shift) => card(shift, () => pick(shift)))}</div></> : <p className="muted">{loading ? m.state.loading : withShifts.size ? s.pickDay : s.noneThisMonth}</p>}</div>
  </>;
}
