import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import type { Perm, Role, State, TeamMember } from './types';
import { colorFor, initialsOf } from './lib';

/**
 * Portal state lives on the server (apps/business/portal_state.py). Every
 * answer carries the whole state for the signed-in person, scoped to what
 * they may see, and every change is an action the server checks
 * (apps/business/portal_actions.py). Nothing is kept in the browser.
 */
const API = '/api/business/portal/';

export interface Result {
  ok: boolean;
  status: number;
  code?: string;
  message?: string;
  id?: string;
  redirect?: string;
  draft?: string;
}

interface Toast {
  id: number;
  text: string;
}

interface Ctx {
  state: State | null;
  /** Run a server action. Toasts its message (or error) unless quiet. */
  act: (name: string, data?: Record<string, unknown>, opts?: { quiet?: boolean }) => Promise<Result>;
  call: (path: string, init?: { method?: string; body?: unknown }) => Promise<Result & Record<string, unknown>>;
  toast: (text: string) => void;
  toasts: Toast[];
  refresh: () => Promise<void>;
  offline: boolean;
}

const StoreCtx = createContext<Ctx | null>(null);

export function StoreProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State | null>(null);
  const [offline, setOffline] = useState(false);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const csrf = useRef('');
  const n = useRef(0);

  const toast = useCallback((text: string) => {
    const id = ++n.current;
    setToasts((t) => [...t, { id, text }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 3600);
  }, []);

  const call = useCallback(async (path: string, init: { method?: string; body?: unknown } = {}) => {
    const method = init.method ?? (init.body === undefined ? 'GET' : 'POST');
    let res: Response;
    try {
      res = await fetch(API + path, {
        method,
        credentials: 'same-origin',
        headers: { Accept: 'application/json', ...(method !== 'GET' ? { 'Content-Type': 'application/json', 'X-CSRFToken': csrf.current } : {}) },
        body: method !== 'GET' ? JSON.stringify(init.body ?? {}) : undefined,
      });
    } catch {
      setOffline(true);
      return { ok: false, status: 0, code: 'offline', message: 'Couldn’t reach A Good Fit. Check your connection and try again.' };
    }
    setOffline(false);
    let body: Record<string, unknown> = {};
    try {
      body = await res.json();
    } catch {
      /* empty or not JSON */
    }
    if (typeof body.csrf === 'string') csrf.current = body.csrf;
    if (body.state) setState(body.state as State);
    if (res.status === 403 && body.code === 'CSRF') csrf.current = '';
    return {
      ...body,
      ok: res.ok,
      status: res.status,
      message: (body.message as string) ?? (body.detail as string) ?? (res.ok ? undefined : 'Something went wrong. Please try again.'),
    } as Result & Record<string, unknown>;
  }, []);

  const refresh = useCallback(async () => {
    await call('state/');
  }, [call]);

  useEffect(() => {
    refresh();
    // Pick up changes made elsewhere (another teammate, the review team) when the tab comes back.
    const onFocus = () => document.visibilityState === 'visible' && refresh();
    document.addEventListener('visibilitychange', onFocus);
    return () => document.removeEventListener('visibilitychange', onFocus);
  }, [refresh]);

  const act = useCallback(
    async (name: string, data: Record<string, unknown> = {}, opts: { quiet?: boolean } = {}) => {
      const r = await call(`do/${name}/`, { body: { timezone: Intl.DateTimeFormat().resolvedOptions().timeZone, ...data } });
      if (r.redirect) {
        window.location.href = r.redirect;
        return r;
      }
      if (r.message && (!r.ok || !opts.quiet)) toast(r.message);
      return r;
    },
    [call, toast],
  );

  const value = useMemo(() => ({ state, act, call, toast, toasts, refresh, offline }), [state, act, call, toast, toasts, refresh, offline]);
  return <StoreCtx.Provider value={value}>{children}</StoreCtx.Provider>;
}

export function useStore() {
  const ctx = useContext(StoreCtx);
  if (!ctx) throw new Error('useStore outside StoreProvider');
  return ctx;
}

/** Everything a page needs about the account on screen. */
export function useAccount() {
  const { state: s, act, call, toast } = useStore();
  const state = s as State;
  const signedInAs = state.accounts.find((a) => a.id === state.accountId) ?? state.accounts[0];
  const viewing = signedInAs.kind === 'house' && state.viewAs ? state.accounts.find((a) => a.id === state.viewAs) : undefined;
  const readOnly = !!viewing;
  const account = viewing ?? signedInAs;
  const club = state.clubs.find((c) => c.accountId === account.id);
  const team = state.team.filter((t) => t.accountId === account.id);
  const meInfo = state.me;
  const me: TeamMember | undefined = readOnly
    ? undefined
    : (team.find((t) => t.id === meInfo?.id) ??
      (meInfo
        ? { id: meInfo.id, accountId: account.id, name: meInfo.name, initials: initialsOf(meInfo.name), color: colorFor(meInfo.name), sub: '', role: meInfo.role as Role }
        : undefined));
  /** The server decides; this only hides and disables. */
  const can = (p: Perm) => !readOnly && !!meInfo?.perms[p];
  const events = state.events.filter((e) => e.accountId === account.id);
  const suggestions = state.suggestions.filter((x) => x.accountId === account.id);
  const owner = team.find((t) => t.role === 'Owner' && t.id !== me?.id);
  const isAdmin = account.kind === 'house';
  /** House owners and admins: verify, review, offboard, View as partner. */
  const adminTools = isAdmin && !!meInfo?.admin;

  return { state, act, call, toast, account, club, team, me, can, events, suggestions, owner, isAdmin, adminTools, readOnly, signedInAs };
}
