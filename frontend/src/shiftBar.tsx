import * as Dialog from "@radix-ui/react-dialog";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, query } from "./api";
import { Icon } from "./components/Brand";
import { useToast } from "./components/Feedback";
import { cairoDate, useApi } from "./hooks";
import { formatMessage, useI18n } from "./i18n";
import { addDays, cairoParts, usePeriod, validShift, type Shift } from "./period";
import { can, useRole } from "./role";
import { useBranches } from "./branches";

type BranchShift = Shift & { branch_id?: string; branch_name?: string; branch_name_ar?: string | null };
/** With several branches and none chosen: no shifts, each branch's open one. */
type ShiftList = { items: Shift[]; open: Shift | null; open_by_branch?: BranchShift[] };
type Range = { from: string; to: string };

/** How many days the bar shows before "Older shifts". */
const WEEK = 7;

/**
 * The period control of every page with a list: the shifts of the last
 * week, newest first and grouped by day, the open one first and chosen by
 * default. A day's title picks the whole day; Older shifts and Period (a
 * range of days) sit folded under the bar. The choice is shared between
 * pages. ``children`` (search and filters) go under it in the same card.
 */
export function PeriodBar({ token, actions, children, allowClose = false }: { token: string; actions?: ReactNode; children?: ReactNode; allowClose?: boolean }) {
  const { locale, messages: m } = useI18n(); const s = m.shifts; const d = m.dashboard; const role = useRole(); const toast = useToast();
  const { period, setPeriod, setOpen } = usePeriod(); const { choose } = useBranches();
  const tag = locale === "ar" ? "ar-EG" : "en-GB";
  const today = cairoDate(); const firstShown = addDays(today, 1 - WEEK);
  const week = useApi<ShiftList>("/shifts" + query({ date_from: firstShown, date_to: today }), token, true);
  const listed = useMemo(() => {
    const items = week.data && Array.isArray(week.data.items) ? week.data.items.filter(validShift) : [];
    const open = week.data && validShift(week.data.open) ? week.data.open : null;
    const all = open && !items.some((item) => item.id === open.id) ? [open, ...items] : items;
    // A shift closed the minute it opened covers nothing: leave it out.
    return all.filter((shift) => !shift.closed_at || shift.closed_at > shift.opened_at).sort((a, b) => b.opened_at.localeCompare(a.opened_at));
  }, [week.data]);
  const open = listed.find((shift) => !shift.closed_at) ?? null;
  // All branches: shifts are per branch, so each branch's open shift is a way into it.
  const perBranch = week.data && Array.isArray(week.data.open_by_branch) ? week.data.open_by_branch.filter((shift): shift is BranchShift => validShift(shift)) : null;
  // Every page counts the open shift until something else is chosen: keep it known to them.
  const openKey = open ? open.id + open.opened_at : week.data ? "none" : "";
  useEffect(() => { if (openKey) setOpen(open); }, [openKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const chosenShift = period?.kind === "shift" ? (listed.find((shift) => shift.id === period.shift.id) ?? period.shift) : null;
  const active = period === null ? open : chosenShift;
  const older = chosenShift !== null && !listed.some((shift) => shift.id === chosenShift.id) ? chosenShift : null;
  const groups = useMemo(() => {
    const byDay = new Map<string, Shift[]>();
    for (const shift of [...listed, ...(older ? [older] : [])]) byDay.set(shift.day, [...(byDay.get(shift.day) ?? []), shift]);
    return [...byDay.entries()];
  }, [listed, older]);
  const dayName = (iso: string) => new Date(iso + "T12:00:00Z").toLocaleDateString(tag, { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });
  const dayTitle = (iso: string) => iso === today ? `${d.today} · ${dayName(iso)}` : iso === addDays(today, -1) ? `${d.yesterday} · ${dayName(iso)}` : dayName(iso);
  const clock = (iso: string) => new Date(iso).toLocaleTimeString(tag, { hour: "numeric", minute: "2-digit", timeZone: "Africa/Cairo" });
  const weekday = (iso: string) => new Date(cairoParts(new Date(iso))[0] + "T12:00:00Z").toLocaleDateString(tag, { weekday: "long", timeZone: "UTC" });
  /** "From Sunday 4:00 PM" and "To Monday 12:00 AM" (or "Still open"). */
  const from = (shift: Shift) => formatMessage(s.fromAt, { day: weekday(shift.opened_at), time: clock(shift.opened_at) });
  const to = (shift: Shift) => shift.closed_at ? formatMessage(s.toAt, { day: weekday(shift.closed_at), time: clock(shift.closed_at) }) : s.stillOpen;
  const shortDay = (iso: string) => new Date(iso + "T12:00:00Z").toLocaleDateString(tag, { day: "numeric", month: "short", timeZone: "UTC" });
  const number = (value: number) => new Intl.NumberFormat(tag).format(value);
  // A company that works by date: one day per branch, closed by itself, named by its date.
  const byDay = role.byDay ?? null;
  const endsAt = byDay ? new Date(`2026-01-01T${byDay.endsAt}:00Z`).toLocaleTimeString(tag, { hour: "numeric", minute: "2-digit", timeZone: "UTC" }) : "";
  const label = (shift: Shift) => byDay ? dayName(shift.day) : formatMessage(s.label, { number: number(shift.number) });
  const [busy, setBusy] = useState(false);
  async function closeShift() {
    if (!open) return; setBusy(true);
    try {
      await api<{ opened?: Shift }>("/shifts/close", token, { method: "POST", body: JSON.stringify({ note: null, language: locale }) });
      toast(formatMessage(s.closed, { number: number(open.number) }));
      setPeriod(null); week.reload();
    } catch (caught) { toast(caught instanceof Error ? (caught.message === "shift_just_opened" ? s.justOpened : caught.message) : s.failed, true); }
    finally { setBusy(false); }
  }
  // Older shifts and Period stay folded away; open while one of them is in use.
  const [more, setMore] = useState(false);
  // Keep the chosen shift (or day) in view.
  const strip = useRef<HTMLDivElement>(null);
  const chosenKey = period?.kind === "day" ? period.day : period?.kind === "range" ? period.from + period.to : active?.id ?? "";
  useEffect(() => { strip.current?.querySelector<HTMLElement>(".shift-card.active, .shift-day.whole")?.scrollIntoView?.({ block: "nearest", inline: "nearest" }); }, [chosenKey, groups.length]);
  const card = (shift: Shift, onPick?: () => void) => {
    const on = !onPick && shift.id === active?.id;
    return <button key={shift.id} type="button" className={"shift-card" + (on ? " active" : "") + (shift.closed_at ? " closed" : " live")} aria-pressed={onPick ? undefined : on} title={shift.note ?? undefined} onClick={onPick ?? (() => setPeriod(shift.closed_at ? { kind: "shift", shift } : null))}>
      <span className="shift-name">{!shift.closed_at && <span className="live-dot" role="img" aria-label={s.open} title={s.open} />}{label(shift)}{shift.adjusted && <span className="shift-adjusted" title={s.adjustedTip}>{s.adjusted}</span>}</span>
      <small className="shift-when"><span>{from(shift)}</span><span>{byDay && !shift.closed_at ? formatMessage(s.dayOpen, { time: endsAt }) : to(shift)}</span></small>{shift.closed_at && <span className="shift-stamp" aria-hidden="true">{byDay ? s.dayClosed : s.stamp}</span>}</button>;
  };
  const showing = perBranch && period === null ? <><strong>{d.today}</strong> · {s.allBranches}</>
    : period?.kind === "day" ? <><strong>{formatMessage(s.wholeDay, { day: dayTitle(period.day) })}</strong></>
    : period?.kind === "range" ? <><strong>{s.period}</strong> · {formatMessage(s.rangeFromTo, { from: dayName(period.from), to: dayName(period.to) })}</>
    : active ? <><strong>{label(active)}</strong> · {from(active)} · {to(active)}</> : null;
  // A day or range beyond the bar shows as a chip that goes back to the open shift.
  const chip = period?.kind === "range" ? `${shortDay(period.from)} – ${shortDay(period.to)}` : period?.kind === "day" && !groups.some(([day]) => day === period.day) ? shortDay(period.day) : "";
  return <div className="shift-bar">
    <div className="shift-bar-head"><h2>{byDay ? s.daysTitle : s.title}</h2>{(byDay ? listed.length > 1 : groups.length > 1) && <span className="hint">{byDay ? s.swipeDays : s.swipeHint}</span>}</div>
    {perBranch ? <><p className="shift-branches-note">{s.perBranch}</p><div className="shift-strip shift-branches" role="group" aria-label={s.title}>
      {perBranch.map((shift) => <button key={shift.id} type="button" className="shift-card live" title={s.openBranch} onClick={() => { setPeriod(null); setOpen(null); if (shift.branch_id) choose(shift.branch_id); }}>
        <span className="shift-name"><span className="live-dot" aria-hidden="true" />{(locale === "ar" ? shift.branch_name_ar || shift.branch_name : shift.branch_name) ?? ""}</span>
        <small className="shift-when"><span>{label(shift)} · {from(shift)}</span><span>{s.openBranch}</span></small></button>)}
    </div></> : byDay ? <div className="shift-strip by-day by-date" role="group" aria-label={s.daysTitle} ref={strip}>{listed.map((shift) => card(shift))}{older && card(older)}</div>
    : <div className="shift-strip by-day" role="group" aria-label={s.title} ref={strip}>
      {groups.map(([day, shifts]) => {
        // The chosen day, or every day of the chosen period, is outlined with its shifts.
        const picked = period?.kind === "day" && period.day === day; const whole = picked || (period?.kind === "range" && day >= period.from && day <= period.to);
        return <div key={day} className={"shift-day" + (whole ? " whole" : "")}>
        <button type="button" className="shift-day-title" aria-pressed={whole} title={s.wholeDayHint} onClick={() => setPeriod(picked ? null : { kind: "day", day })}>{dayTitle(day)}<span className="whole-day">{s.allDay}</span></button>
        <div className="shift-day-cards">{shifts.map((shift) => card(shift))}</div></div>; })}
    </div>}
    <div className="shift-chosen">
      {showing && <p><span className="muted">{s.showing}</span> {showing}</p>}
      <div className="shift-actions">
        {chip && <button type="button" className="period-chip" aria-label={s.backToOpen} title={s.backToOpen} onClick={() => setPeriod(null)}>{chip}<Icon name="close" size={14} /></button>}
        <button type="button" className={"more-toggle" + (more ? " open" : "")} aria-expanded={more} aria-controls="period-more" onClick={() => setMore(!more)}><Icon name="calendar" size={16} />{byDay ? s.moreDays : s.more}<Icon name="chevron" size={16} /></button>
        {allowClose && !byDay && can(role, "action.close_shift") && open && active?.id === open.id && <button type="button" className="close-shift" disabled={busy} onClick={() => void closeShift()}><Icon name="logout" size={16} />{busy ? s.closing : formatMessage(s.close, { number: number(open.number) })}</button>}
        {actions}
      </div>
    </div>
    <div id="period-more" className={"period-more" + (more ? " open" : "")} hidden={!more}>
      {!perBranch && <OlderShifts token={token} tag={tag} today={today} firstShown={firstShown} pickShift={(shift) => setPeriod({ kind: "shift", shift })} pickDay={(day) => setPeriod({ kind: "day", day })} card={card} />}
      <PeriodRange tag={tag} today={today} current={period?.kind === "range" ? { from: period.from, to: period.to } : null} apply={(range) => setPeriod(range ? { kind: "range", ...range } : null)} />
    </div>
    {children && <div className="period-filters">{children}</div>}
  </div>;
}

/** The month grid both calendars draw: weeks start on Saturday, as in Egypt. */
function MonthGrid({ tag, month, today, mark, disabled, onDay, label }: { tag: string; month: string; today: string; mark: (iso: string) => string; disabled: (iso: string) => boolean; onDay: (iso: string) => void; label: (iso: string) => string }) {
  const first = month + "-01";
  const next = (() => { const value = new Date(first + "T12:00:00Z"); value.setUTCMonth(value.getUTCMonth() + 1); return value.toISOString().slice(0, 10); })();
  const last = addDays(next, -1);
  const lead = (new Date(first + "T12:00:00Z").getUTCDay() + 1) % 7;
  const days = Array.from({ length: Number(last.slice(8)) }, (_, index) => addDays(first, index));
  const weekdays = Array.from({ length: 7 }, (_, index) => new Date(Date.UTC(2026, 10, 28 + index, 12)).toLocaleDateString(tag, { weekday: "narrow", timeZone: "UTC" }));
  return <div className="month-grid">
    {weekdays.map((name, index) => <span key={"h" + index} className="weekday" aria-hidden="true">{name}</span>)}
    {Array.from({ length: lead }, (_, index) => <span key={"e" + index} />)}
    {days.map((iso) => <button key={iso} type="button" className={"month-day " + mark(iso) + (iso === today ? " today" : "")} disabled={disabled(iso)} aria-label={label(iso)} onClick={() => onDay(iso)}>{new Intl.NumberFormat(tag).format(Number(iso.slice(8)))}</button>)}
  </div>;
}

/** Month navigation: ‹ and › are mirrored by the text direction itself in Arabic. */
function MonthNav({ tag, month, today, setMonth }: { tag: string; month: string; today: string; setMonth: (month: string) => void }) {
  const { messages: m } = useI18n(); const s = m.shifts;
  const move = (by: number) => { const value = new Date(month + "-01T12:00:00Z"); value.setUTCMonth(value.getUTCMonth() + by); setMonth(value.toISOString().slice(0, 7)); };
  const name = new Date(month + "-01T12:00:00Z").toLocaleDateString(tag, { month: "long", year: "numeric", timeZone: "UTC" });
  return <div className="month-nav"><button type="button" className="icon-button" aria-label={s.previousMonth} onClick={() => move(-1)}><span aria-hidden="true">‹</span></button><strong>{name}</strong><button type="button" className="icon-button" aria-label={s.nextMonth} disabled={month >= today.slice(0, 7)} onClick={() => move(1)}><span aria-hidden="true">›</span></button></div>;
}

/** "Period": any range of whole days, with Last 7 days and This month one tap away. */
function PeriodRange({ tag, today, current, apply }: { tag: string; today: string; current: Range | null; apply: (range: Range | null) => void }) {
  const { messages: m } = useI18n(); const s = m.shifts;
  const [isOpen, setOpen] = useState(false);
  const [month, setMonth] = useState(today.slice(0, 7));
  const [picked, setPicked] = useState<Range | null>(current);
  const [start, setStart] = useState<string | null>(null);
  // Each opening starts from what is applied now.
  const openChange = (next: boolean) => { if (next) { setPicked(current); setStart(null); setMonth((current?.to ?? today).slice(0, 7)); } setOpen(next); };
  const dayLabel = (iso: string) => new Date(iso + "T12:00:00Z").toLocaleDateString(tag, { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });
  // First tap starts the range, the second ends it (either order).
  const tap = (iso: string) => { if (start === null) { setStart(iso); setPicked({ from: iso, to: iso }); } else { setPicked(start <= iso ? { from: start, to: iso } : { from: iso, to: start }); setStart(null); } };
  const days = picked ? Math.round((Date.parse(picked.to) - Date.parse(picked.from)) / 86400000) + 1 : 0;
  const mark = (iso: string) => !picked ? "" : iso === picked.from && iso === picked.to ? "chosen" : iso === picked.from ? "chosen range-start" : iso === picked.to ? "chosen range-end" : iso > picked.from && iso < picked.to ? "in-range" : "";
  const preset = (range: Range) => { setPicked(range); setStart(null); setMonth(range.to.slice(0, 7)); };
  return <Dialog.Root open={isOpen} onOpenChange={openChange}>
    <Dialog.Trigger asChild><button type="button" className={"older-shifts" + (current ? " in-use" : "")}><span className="older-icon" aria-hidden="true"><Icon name="range" size={18} /></span><span className="older-text"><strong>{s.period}</strong><small>{s.rangeHint}</small></span></button></Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className="dialog-overlay sheet-overlay" />
      <Dialog.Content className="dialog shift-sheet" aria-describedby={undefined}>
        <div className="dialog-heading"><Dialog.Title>{s.period}</Dialog.Title><Dialog.Close asChild><button className="icon-button" type="button" aria-label={m.common.close}><Icon name="close" /></button></Dialog.Close></div>
        <div className="range-presets"><button type="button" onClick={() => preset({ from: addDays(today, -6), to: today })}>{s.last7}</button><button type="button" onClick={() => preset({ from: today.slice(0, 8) + "01", to: today })}>{s.thisMonth}</button></div>
        <MonthNav tag={tag} month={month} today={today} setMonth={setMonth} />
        <MonthGrid tag={tag} month={month} today={today} mark={mark} disabled={(iso) => iso > today} onDay={tap} label={dayLabel} />
        <p className="range-summary-line">{picked ? formatMessage(s.rangeSummary, { from: dayLabel(picked.from), to: dayLabel(picked.to), days: new Intl.NumberFormat(tag).format(days) }) : s.rangePick}</p>
        <div className="dialog-actions">{current && <button type="button" className="quiet-button" onClick={() => { apply(null); setOpen(false); }}>{s.backToOpen}</button>}<button type="button" disabled={!picked || start !== null} onClick={() => { if (picked) apply(picked); setOpen(false); }}>{s.showRange}</button></div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}

/** "Older shifts": a month calendar of the days with shifts; a day shows its shifts, or all of it. */
function OlderShifts(props: { token: string; tag: string; today: string; firstShown: string; pickShift: (shift: Shift) => void; pickDay: (day: string) => void; card: (shift: Shift, pick: () => void) => ReactNode }) {
  const { messages: m } = useI18n(); const s = m.shifts; const older = useRole().byDay ? s.olderDays : s.older;
  const [isOpen, setOpen] = useState(false);
  return <Dialog.Root open={isOpen} onOpenChange={setOpen}>
    <Dialog.Trigger asChild><button type="button" className="older-shifts"><span className="older-icon" aria-hidden="true"><Icon name="calendar" size={18} /></span><span className="older-text"><strong>{older}</strong><small>{s.olderHint}</small></span></button></Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className="dialog-overlay sheet-overlay" />
      <Dialog.Content className="dialog shift-sheet" aria-describedby={undefined}>
        <div className="dialog-heading"><Dialog.Title>{older}</Dialog.Title><Dialog.Close asChild><button className="icon-button" type="button" aria-label={m.common.close}><Icon name="close" /></button></Dialog.Close></div>
        <MonthOfShifts {...props} pickShift={(shift) => { props.pickShift(shift); setOpen(false); }} pickDay={(day) => { props.pickDay(day); setOpen(false); }} />
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}

/** A month: days with shifts carry a dot and can be chosen; the chosen day's shifts appear under it. */
function MonthOfShifts({ token, tag, today, firstShown, pickShift, pickDay, card }: { token: string; tag: string; today: string; firstShown: string; pickShift: (shift: Shift) => void; pickDay: (day: string) => void; card: (shift: Shift, pick: () => void) => ReactNode }) {
  const { messages: m } = useI18n(); const s = m.shifts;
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
  const dayLabel = (iso: string) => new Date(iso + "T12:00:00Z").toLocaleDateString(tag, { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });
  return <>
    <MonthNav tag={tag} month={month} today={today} setMonth={(value) => { setMonth(value); setDay(null); }} />
    <div aria-busy={loading}><MonthGrid tag={tag} month={month} today={today} mark={(iso) => (withShifts.has(iso) ? "has" : "") + (iso === day ? " chosen" : "")} disabled={(iso) => !withShifts.has(iso)} onDay={setDay} label={dayLabel} /></div>
    <div className="sheet-shifts">{day ? <><p className="muted">{formatMessage(s.ofDay, { day: dayLabel(day) })}</p><div className="shift-day-cards">{ofDay.map((shift) => card(shift, () => pickShift(shift)))}</div><button type="button" className="quiet-button whole-day-button" onClick={() => pickDay(day)}>{formatMessage(s.wholeDay, { day: dayLabel(day) })}</button></> : <p className="muted">{loading ? m.state.loading : withShifts.size ? s.pickDay : s.noneThisMonth}</p>}</div>
  </>;
}
