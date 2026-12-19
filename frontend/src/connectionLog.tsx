import * as Dialog from "@radix-ui/react-dialog";
import { useEffect, useMemo, useState } from "react";
import { api, query } from "./api";
import { Icon } from "./components/Brand";
import { cairoDate } from "./hooks";
import { formatMessage, useI18n } from "./i18n";
import type { ConnectionDay } from "./types";

type Phone = { id: string; name: string; sms: boolean };

const parts = (iso: string) => {
  const found = Object.fromEntries(new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Cairo", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(new Date(iso)).map((part) => [part.type, part.value]));
  return { day: `${found.year}-${found.month}-${found.day}`, minute: Number(found.hour) * 60 + Number(found.minute) };
};

/** Where an instant falls on the selected day's 24-hour strip, 0 to 1440; the part outside the day is cut off. */
const onStrip = (iso: string, day: string) => { const at = parts(iso); return at.day < day ? 0 : at.day > day ? 1440 : at.minute; };

/**
 * One phone's contacts with the server on one day, and the gaps between them.
 * The list shows each gap whole; only the strip is cut to the selected day.
 */
export function ConnectionLog({ token, phones }: { token: string; phones: Phone[] }) {
  const { locale, messages: m } = useI18n(); const c = m.connectionLog;
  const tag = locale === "ar" ? "ar-EG" : "en-GB";
  const [isOpen, setOpen] = useState(false);
  const ordered = useMemo(() => [...phones].sort((a, b) => Number(b.sms) - Number(a.sms)), [phones]);
  const [phone, setPhone] = useState(""); const [day, setDay] = useState(() => cairoDate());
  const [data, setData] = useState<ConnectionDay | null>(null); const [error, setError] = useState(""); const [loading, setLoading] = useState(false);
  const chosen = phone || ordered[0]?.id || "";
  useEffect(() => {
    if (!isOpen || !chosen || !day) return;
    // The state is reset whenever the phone or day changes, as useApi does.
    let active = true; setLoading(true); // eslint-disable-line react-hooks/set-state-in-effect
    setError("");
    api<ConnectionDay>("/bank-sms/connection" + query({ device_id: chosen, day }), token)
      .then((body) => { if (active) setData(body); })
      .catch((caught) => { if (active) { setData(null); setError(caught instanceof Error ? caught.message : c.failed); } })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [isOpen, chosen, day, token, c.failed]);
  const clock = (iso: string) => new Date(iso).toLocaleTimeString(tag, { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "Africa/Cairo" });
  const stamp = (iso: string) => parts(iso).day === day ? clock(iso) : `${new Date(parts(iso).day + "T12:00:00Z").toLocaleDateString(tag, { day: "numeric", month: "short", timeZone: "UTC" })} ${clock(iso)}`;
  const causes = c.causes as Record<string, string>;
  const gaps = data?.gaps ?? [];
  // Nothing is known before the log starts: no data, which is not "connected".
  const startDay = data?.log_starts ? parts(data.log_starts).day : null;
  const beforeLog = !!data && (startDay === null || day < startDay);
  const noData = startDay === null || startDay > day ? 1440 : startDay === day && data?.log_starts ? parts(data.log_starts).minute : 0;
  // The rest of today has not happened yet: no data either.
  const today = cairoDate();
  const nowAt = parts(new Date().toISOString()).minute;
  const future = day === today ? 1440 - nowAt : day > today ? 1440 : 0;
  const notice = !data || !beforeLog ? null : startDay === null ? c.noLog : formatMessage(c.logStarts, { date: new Date(data.log_starts as string).toLocaleDateString(tag, { day: "numeric", month: "short", year: "numeric", timeZone: "Africa/Cairo" }) });
  return <Dialog.Root open={isOpen} onOpenChange={setOpen}>
    <Dialog.Trigger asChild><button type="button" className="secondary"><Icon name="calendar" size={16} />{c.button}</button></Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className="dialog-overlay" />
      <Dialog.Content className="dialog" aria-describedby={undefined}>
        <div className="dialog-heading"><Dialog.Title>{c.title}</Dialog.Title><Dialog.Close asChild><button className="icon-button" type="button" aria-label={m.common.close}><Icon name="close" /></button></Dialog.Close></div>
        <div className="toolbar">
          <label>{c.phone}<select value={chosen} onChange={(event) => setPhone(event.target.value)}>{ordered.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
          <label>{c.day}<input type="date" value={day} min={cairoDate(30)} max={cairoDate()} onChange={(event) => setDay(event.target.value)} /></label>
        </div>
        {loading && <p className="muted">{c.loading}</p>}
        {error && <p className="error" role="alert">{error}</p>}
        {!loading && !error && data && (data.contacts === 0 && gaps.length === 0 ? <p className="empty-inline">{notice ?? c.empty}</p> : <>
          {notice && <p className="empty-inline">{notice}</p>}
          {data.contacts > 0 && <p>{formatMessage(c.summary, { count: new Intl.NumberFormat(tag).format(data.contacts), first: data.first_at ? clock(data.first_at) : "—", last: data.last_at ? clock(data.last_at) : "—" })}</p>}
          <div className="connection-strip" role="img" aria-label={c.stripLabel} dir="ltr" style={{ position: "relative", height: "1.25rem", background: "var(--success)", borderRadius: 4, overflow: "hidden" }}>
            {gaps.map((gap) => { const from = onStrip(gap.from, day); const to = onStrip(gap.to, day); return to > from ? <span key={gap.from} style={{ position: "absolute", top: 0, bottom: 0, left: `${from / 14.4}%`, width: `${(to - from) / 14.4}%`, background: "#c0392b" }} /> : null; })}
            {future > 0 && <span data-testid="strip-future" style={{ position: "absolute", top: 0, bottom: 0, left: `${(1440 - future) / 14.4}%`, width: `${future / 14.4}%`, background: "var(--line-strong)" }} />}
            {noData > 0 && <span data-testid="strip-unknown" style={{ position: "absolute", top: 0, bottom: 0, left: 0, width: `${noData / 14.4}%`, background: "var(--line-strong)" }} />}
          </div>
          <div dir="ltr" style={{ display: "flex", justifyContent: "space-between", fontSize: ".75rem" }}>{["00", "06", "12", "18", "24"].map((hour) => <span key={hour}>{hour}</span>)}</div>
          {gaps.length === 0 ? <p className="empty-inline">{c.noGaps}</p> : <ul className="connection-gaps">
            {gaps.map((gap) => <li key={gap.from}>
              <strong>{stamp(gap.from)} – {gap.open ? c.stillOpen : stamp(gap.to)}</strong> · {formatMessage(c.minutes, { count: new Intl.NumberFormat(tag).format(gap.minutes) })} · <span>{causes[gap.cause] ?? causes.unknown}</span>
              {gap.fixes.length > 0 && <ul>{gap.fixes.map((fix) => <li key={fix.cause}>{locale === "ar" ? fix.ar : fix.en}</li>)}</ul>}
            </li>)}
          </ul>}
        </>)}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
