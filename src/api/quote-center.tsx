import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { api, unwrapList } from "./client";
import { realtimeQuoteSchema, type RealtimeQuote } from "./schemas/quotes";
import { isRealtimePolling } from "@/lib/session";
import { useMarketClock } from "@/lib/marketClock";
import { STALE } from "./hooks/staleTimes";

export type { RealtimeQuote };

/**
 * 报价中心(FRONTEND_ARCHITECTURE §2 / FRONTEND_SPECS ⑤)。
 * 页面经 useQuote/useQuotes 注册 code → 单一 /quote/realtime 批量轮询 → 外部 store keyed by ts_code →
 * useSyncExternalStore 按 code 精准订阅(行情未变保持引用 → 只变动订阅者重渲)。**禁页面各自轮询。**
 * 盘中轮询(~5s)、盘后/午休/周末静默(显收盘价)。标签隐藏暂停(refetchIntervalInBackground:false)。
 */
export class QuoteStore {
  private quotes = new Map<string, RealtimeQuote>();
  private listeners = new Set<() => void>();
  version = 0;

  subscribe = (cb: () => void) => {
    this.listeners.add(cb);
    return () => {
      this.listeners.delete(cb);
    };
  };

  getQuote = (code: string): RealtimeQuote | undefined => this.quotes.get(code);

  setQuotes = (list: RealtimeQuote[]) => {
    let changed = false;
    for (const q of list) {
      const prev = this.quotes.get(q.ts_code);
      if (
        !prev ||
        prev.price !== q.price ||
        prev.pct_chg !== q.pct_chg ||
        prev.quote_time !== q.quote_time ||
        prev.status !== q.status
      ) {
        this.quotes.set(q.ts_code, q);
        changed = true;
      }
    }
    if (changed) {
      this.version += 1;
      this.listeners.forEach((l) => l());
    }
  };
}

interface QuoteContextValue {
  store: QuoteStore;
  register: (code: string) => void;
  unregister: (code: string) => void;
}

const QuoteContext = createContext<QuoteContextValue | null>(null);

export function QuoteProvider({ children }: { children: ReactNode }) {
  const storeRef = useRef<QuoteStore | null>(null);
  if (!storeRef.current) storeRef.current = new QuoteStore();
  const store = storeRef.current;

  const refCounts = useRef(new Map<string, number>());
  const [codes, setCodes] = useState<string[]>([]);

  const register = useCallback((code: string) => {
    if (!code) return;
    const next = (refCounts.current.get(code) ?? 0) + 1;
    refCounts.current.set(code, next);
    if (next === 1) setCodes(Array.from(refCounts.current.keys()).sort());
  }, []);

  const unregister = useCallback((code: string) => {
    if (!code) return;
    const next = (refCounts.current.get(code) ?? 0) - 1;
    if (next <= 0) {
      refCounts.current.delete(code);
      setCodes(Array.from(refCounts.current.keys()).sort());
    } else {
      refCounts.current.set(code, next);
    }
  }, []);

  // 时段只订阅全应用唯一边界源；不再自建 30s interval。
  const { session } = useMarketClock();
  const polling = isRealtimePolling(session);
  const previousPolling = useRef(polling);

  // V-2 靶向修:useQuery 仅当轮询引擎——queryFn 落地即写 store(与消费者更新同一微任务,
  // React 18 批处理进一个 commit),`notifyOnChangeProps: []` 让 Provider 对 data/isFetching
  // **零重渲**(修前每拍 3 commits:isFetching true/false + data effect → 修后每拍 1)。
  const quoteQuery = useQuery({
    queryKey: ["quote", "realtime", codes],
    enabled: codes.length > 0,
    queryFn: ({ signal }) =>
      api.get<unknown>("/quote/realtime", { ts_codes: codes.join(",") }, { signal }).then((d) => {
        const list = unwrapList(d, realtimeQuoteSchema);
        store.setQuotes(list);
        return list;
      }),
    refetchInterval: polling ? STALE.realtime : false,
    refetchIntervalInBackground: false,
    staleTime: STALE.realtime,
    notifyOnChangeProps: [],
  });

  // 09:15 / 午休恢复后立即取一拍；同一 session 内的 09:30 边界不重复 GET。
  useEffect(() => {
    const resumed = !previousPolling.current && polling;
    previousPolling.current = polling;
    if (resumed && codes.length > 0) void quoteQuery.refetch();
  }, [codes.length, polling, quoteQuery]);

  const value = useMemo<QuoteContextValue>(() => ({ store, register, unregister }), [store, register, unregister]);
  return <QuoteContext.Provider value={value}>{children}</QuoteContext.Provider>;
}

function useQuoteContext(): QuoteContextValue {
  const ctx = useContext(QuoteContext);
  if (!ctx) throw new Error("useQuote/useQuotes 必须在 <QuoteProvider> 内使用");
  return ctx;
}

/** 订阅单标的实时行情(精准:仅该 code 变动时重渲)。挂载即注册、卸载即注销。 */
export function useQuote(code: string | undefined): RealtimeQuote | undefined {
  const { store, register, unregister } = useQuoteContext();
  useEffect(() => {
    if (!code) return;
    register(code);
    return () => unregister(code);
  }, [code, register, unregister]);
  return useSyncExternalStore(
    store.subscribe,
    () => (code ? store.getQuote(code) : undefined),
    () => undefined,
  );
}

const EMPTY_QUOTES: Record<string, RealtimeQuote | undefined> = {};

/**
 * 按 codes 内容注册报价，调用方即使每次传新数组，只要内容未变就不重复注销/注册。
 * 返回同一稳定 key，供 useQuotes 的快照回调复用。
 */
export function useQuoteCodesRegistration(
  codes: string[],
  register: (code: string) => void,
  unregister: (code: string) => void,
): string {
  const key = codes.join(",");
  useEffect(() => {
    const registeredCodes = key ? key.split(",") : [];
    registeredCodes.forEach((code) => register(code));
    return () => registeredCodes.forEach((code) => unregister(code));
  }, [key, register, unregister]);
  return key;
}

/**
 * 订阅多标的实时行情(V-2 靶向修:**code-slice 细订阅**——只有**本组 codes** 的行情变化才重渲;
 * 无关 code 的 tick 不再拉着所有 useQuotes 消费者全渲(修前订阅全局 version = 粗订阅病根)。
 * ★getSnapshot 缓存坑:组合快照**内容不变必须返回同一引用**——每次现拼新对象会被 React 判
 * 「快照永远在变」→ 白修照样重渲/getSnapshot-should-be-cached 警告。此处 per-code 引用逐位比对,
 * 全同 → 返回缓存的同一对象;store 侧 per-code 引用本就只在该 code 行情真变时更新。
 */
export function useQuotes(codes: string[]): Record<string, RealtimeQuote | undefined> {
  const { store, register, unregister } = useQuoteContext();
  const key = useQuoteCodesRegistration(codes, register, unregister);
  const cacheRef = useRef<{ parts: (RealtimeQuote | undefined)[]; snap: Record<string, RealtimeQuote | undefined> } | null>(null);
  const getSnapshot = useCallback(() => {
    const parts = codes.map((c) => store.getQuote(c));
    const prev = cacheRef.current;
    if (prev && prev.parts.length === parts.length && parts.every((p, i) => p === prev.parts[i])) return prev.snap;
    const snap: Record<string, RealtimeQuote | undefined> = {};
    codes.forEach((c, i) => {
      snap[c] = parts[i];
    });
    cacheRef.current = { parts, snap };
    return snap;
    // deps 用 key 表达 codes 身份(数组引用逐渲染新建,直接依赖 codes 会破 useCallback 稳定性)。
  }, [key, store]);
  return useSyncExternalStore(store.subscribe, getSnapshot, () => EMPTY_QUOTES);
}
