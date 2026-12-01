import { useEffect, useState } from "react";
import { useI18n } from "./i18n";

/**
 * Speed diagnostics, switched on from the Account page on the phone that
 * stutters. Each switch takes one kind of drawing effect off the whole
 * portal, so trying them one by one on the real phone shows which effect
 * the phone cannot keep up with; the meter measures each swipe.
 */
const KEY = "relay.diag";
export const SWITCHES = ["meter", "noBlur", "noShadow", "noEffects", "noFades"] as const;
export type Switch = (typeof SWITCHES)[number];
const CLASS: Record<Switch, string> = { meter: "diag-meter", noBlur: "diag-no-blur", noShadow: "diag-no-shadow", noEffects: "diag-no-effects", noFades: "diag-no-fades" };

export function readSwitches(): Set<Switch> {
  try { const saved: unknown = JSON.parse(localStorage.getItem(KEY) ?? "[]"); return new Set(Array.isArray(saved) ? saved.filter((item): item is Switch => (SWITCHES as readonly string[]).includes(item)) : []); }
  catch { return new Set(); }
}

export function applySwitches(on: Set<Switch> = readSwitches()) {
  for (const name of SWITCHES) document.documentElement.classList.toggle(CLASS[name], on.has(name));
  window.dispatchEvent(new Event("relay-diag"));
}

function save(on: Set<Switch>) {
  try { localStorage.setItem(KEY, JSON.stringify([...on])); } catch { /* private mode: this visit only */ }
  applySwitches(on);
}

export function DiagnosticsCard() {
  const { messages: m } = useI18n(); const d = m.diagnostics;
  const [on, setOn] = useState(readSwitches);
  const flip = (name: Switch) => { const next = new Set(on); if (next.has(name)) next.delete(name); else next.add(name); setOn(next); save(next); };
  return <section className="panel diagnostics-card">
    <h2>{d.title}</h2><p className="muted">{d.intro}</p>
    {SWITCHES.map((name) => <label key={name} className="diag-switch"><input type="checkbox" checked={on.has(name)} onChange={() => flip(name)} /><span><strong>{d[name][0]}</strong><small>{d[name][1]}</small></span></label>)}
    {on.size > 0 && <button type="button" className="quiet-button" onClick={() => { setOn(new Set()); save(new Set()); }}>{d.reset}</button>}
  </section>;
}

type Gesture = { frames: number; slow: number; worst: number; busy: number; longest: number; style: number; script: string; scrolls: number };

/** The meter: frames of the last swipe and what kept the page busy. */
export function SwipeMeter() {
  const { messages: m } = useI18n(); const d = m.diagnostics;
  const [shown, setShown] = useState(() => readSwitches().has("meter"));
  const [last, setLast] = useState<Gesture | null>(null);
  useEffect(() => { const sync = () => setShown(readSwitches().has("meter")); window.addEventListener("relay-diag", sync); return () => window.removeEventListener("relay-diag", sync); }, []);
  useEffect(() => {
    if (!shown) return;
    let recording = false; let frame = 0; let previous = 0; let stopAt = 0;
    let now: Gesture = { frames: 0, slow: 0, worst: 0, busy: 0, longest: 0, style: 0, script: "", scrolls: 0 };
    const tick = (time: number) => {
      if (previous) { const gap = time - previous; now.frames += 1; if (gap > 25) now.slow += 1; now.worst = Math.max(now.worst, gap); }
      previous = time;
      if (performance.now() < stopAt || recording) frame = requestAnimationFrame(tick);
      else { setLast({ ...now }); previous = 0; frame = 0; }
    };
    const start = () => { recording = true; now = { frames: 0, slow: 0, worst: 0, busy: 0, longest: 0, style: 0, script: "", scrolls: 0 }; if (!frame) { previous = 0; frame = requestAnimationFrame(tick); } };
    const end = () => { recording = false; stopAt = performance.now() + 800; };
    const scrolled = () => { if (recording || performance.now() < stopAt) now.scrolls += 1; };
    // Long animation frames: how long the page itself was busy, and on what.
    let observer: PerformanceObserver | null = null;
    try {
      observer = new PerformanceObserver((list) => {
        if (!recording && performance.now() >= stopAt) return;
        for (const entry of list.getEntries() as unknown as Array<{ duration: number; blockingDuration?: number; styleAndLayoutStart?: number; renderStart?: number; startTime: number; scripts?: Array<{ invoker?: string; sourceURL?: string; duration: number }> }>) {
          now.busy += entry.blockingDuration ?? 0; now.longest = Math.max(now.longest, entry.duration);
          if (entry.styleAndLayoutStart) now.style += Math.max(0, entry.startTime + entry.duration - entry.styleAndLayoutStart);
          const top = (entry.scripts ?? []).sort((a, b) => b.duration - a.duration)[0];
          if (top && top.duration > 10) now.script = `${top.invoker ?? ""} ${Math.round(top.duration)}ms`;
        }
      });
      observer.observe({ type: "long-animation-frame", buffered: false });
    } catch { observer = null; }
    document.addEventListener("touchstart", start, { capture: true, passive: true });
    document.addEventListener("touchend", end, { capture: true, passive: true });
    document.addEventListener("touchcancel", end, { capture: true, passive: true });
    document.addEventListener("scroll", scrolled, { capture: true, passive: true });
    return () => { cancelAnimationFrame(frame); observer?.disconnect(); document.removeEventListener("touchstart", start, { capture: true }); document.removeEventListener("touchend", end, { capture: true }); document.removeEventListener("touchcancel", end, { capture: true }); document.removeEventListener("scroll", scrolled, { capture: true }); };
  }, [shown]);
  if (!shown) return null;
  const n = (value: number) => Math.round(value);
  return <div className="swipe-meter" dir="ltr" aria-live="polite">{last ? <>
    <span>{d.frames} {last.frames} · {d.slow} <b className={last.slow > 3 ? "bad" : ""}>{last.slow}</b> · {d.worst} {n(last.worst)}ms</span>
    <span>{d.page} {n(last.busy)}ms · {d.longest} {n(last.longest)}ms · {d.style} {n(last.style)}ms · scroll {last.scrolls}</span>
    {last.script && <span>{last.script}</span>}
  </> : <span>{d.swipe}</span>}</div>;
}
