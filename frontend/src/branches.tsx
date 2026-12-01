import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "./api";

/** A company's branch. Phones, receipts and shifts belong to one. */
export type Branch = { id: string; name: string; name_ar: string | null; active: boolean; device_count: number; close_at: string | null; close_on: boolean };

const KEY = "relay.branch";
const read = (): string | null => { try { return localStorage.getItem(KEY); } catch { return null; } };
let chosen: string | null = read();

/** The branch the portal shows, sent with every request (none: all branches). */
export function branchHeader(): Record<string, string> { return chosen ? { "X-Relay-Branch": chosen } : {}; }

function remember(id: string | null) {
  chosen = id;
  try { if (id) localStorage.setItem(KEY, id); else localStorage.removeItem(KEY); } catch { /* private mode: this tab only */ }
}

export const branchName = (branch: Branch | undefined, locale: string) => branch ? (locale === "ar" ? branch.name_ar || branch.name : branch.name) : "";

type BranchState = { branches: Branch[]; active: Branch[]; chosen: string | null; choose: (id: string | null) => void; reload: () => void };
const BranchContext = createContext<BranchState>({ branches: [], active: [], chosen: null, choose: () => undefined, reload: () => undefined });
export const useBranches = () => useContext(BranchContext);

/** Loads the company's branches. With one active branch nothing is chosen
 * and no picker shows: the portal looks as it did before branches. */
export function BranchProvider({ token, children }: { token: string; children: ReactNode }) {
  const [branches, setBranches] = useState<Branch[]>([]); const [current, setCurrent] = useState<string | null>(() => { chosen = read(); return chosen; }); const [round, setRound] = useState(0);
  useEffect(() => {
    let live = true;
    api<{ items: Branch[] }>("/branches", token).then((body) => {
      if (!live) return;
      const items = Array.isArray(body?.items) ? body.items : []; const active = items.filter((branch) => branch.active);
      setBranches(items);
      // A branch that is gone, switched off, or the only one: show everything.
      if (chosen && (active.length < 2 || !active.some((branch) => branch.id === chosen))) { remember(null); setCurrent(null); }
    }).catch(() => undefined);
    return () => { live = false; };
  }, [token, round]);
  const choose = useCallback((id: string | null) => { remember(id); setCurrent(id); }, []);
  const reload = useCallback(() => setRound((value) => value + 1), []);
  const active = branches.filter((branch) => branch.active);
  return <BranchContext.Provider value={{ branches, active, chosen: active.length > 1 ? current : null, choose, reload }}>{children}</BranchContext.Provider>;
}
