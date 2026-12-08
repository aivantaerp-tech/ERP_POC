import { createContext, useContext, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';

export type Direction = 'ltr' | 'rtl';
interface DirectionCtx {
  direction: Direction;
  setDirection: (d: Direction) => void;
}
const Ctx = createContext<DirectionCtx>({ direction: 'ltr', setDirection: () => undefined });
const KEY = 'erp.direction';

/** Holds the UI direction (LTR / RTL) so Arabic can be enabled without layout changes. */
export function DirectionProvider({ children }: { children: ReactNode }) {
  const [direction, setDirection] = useState<Direction>(() => {
    try {
      return localStorage.getItem(KEY) === 'rtl' ? 'rtl' : 'ltr';
    } catch {
      return 'ltr';
    }
  });
  useEffect(() => {
    document.documentElement.dir = direction;
    try {
      localStorage.setItem(KEY, direction); // UI preference only, never tokens
    } catch {
      /* ignore */
    }
  }, [direction]);
  const value = useMemo(() => ({ direction, setDirection }), [direction]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useDirection = () => useContext(Ctx);
