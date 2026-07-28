import { useSyncExternalStore } from "react";
import { getMarketSessionState, shanghaiClock, shanghaiDateKey, type MarketSessionState } from "./session";

export type MarketBoundaryKind = "midnight" | "auction" | "open" | "morning-close" | "afternoon-open" | "close";

export interface MarketClockSnapshot {
  nowMs: number;
  session: MarketSessionState;
  shanghaiDate: string;
  revision: number;
  refreshRevision: number;
  boundary: MarketBoundaryKind | "resume" | null;
}

const BOUNDARIES: ReadonlyArray<{ kind: MarketBoundaryKind; minute: number; refresh: boolean }> = [
  { kind: "midnight", minute: 0, refresh: true },
  { kind: "auction", minute: 9 * 60 + 15, refresh: false },
  { kind: "open", minute: 9 * 60 + 30, refresh: true },
  { kind: "morning-close", minute: 11 * 60 + 30, refresh: true },
  { kind: "afternoon-open", minute: 13 * 60, refresh: true },
  { kind: "close", minute: 15 * 60, refresh: true },
];

function shanghaiLocalEpoch(year: number, month: number, day: number, minute: number): number {
  return Date.UTC(year, month - 1, day, Math.floor(minute / 60) - 8, minute % 60);
}

export function nextMarketBoundaryAfter(nowMs: number): { atMs: number; kind: MarketBoundaryKind; refresh: boolean } {
  const clock = shanghaiClock(new Date(nowMs));
  for (const boundary of BOUNDARIES) {
    const atMs = shanghaiLocalEpoch(clock.year, clock.month, clock.day, boundary.minute);
    if (atMs > nowMs) return { atMs, ...boundary };
  }
  const atMs = shanghaiLocalEpoch(clock.year, clock.month, clock.day + 1, 0);
  return { atMs, ...BOUNDARIES[0] };
}

function crossedBoundaries(fromMs: number, toMs: number): { crossed: boolean; refresh: boolean; last: MarketBoundaryKind | null } {
  if (toMs <= fromMs) return { crossed: false, refresh: false, last: null };
  let cursor = fromMs;
  let crossed = false;
  let refresh = false;
  let last: MarketBoundaryKind | null = null;
  for (let count = 0; count < 1_000; count += 1) {
    const next = nextMarketBoundaryAfter(cursor);
    if (next.atMs > toMs) break;
    crossed = true;
    refresh ||= next.refresh;
    last = next.kind;
    cursor = next.atMs;
  }
  return { crossed, refresh, last };
}

function initialSnapshot(nowMs: number): MarketClockSnapshot {
  const now = new Date(nowMs);
  return {
    nowMs,
    session: getMarketSessionState(now),
    shanghaiDate: shanghaiDateKey(now),
    revision: 0,
    refreshRevision: 0,
    boundary: null,
  };
}

/** 单例外部时钟：只用一个下一边界 timeout；隐藏期间停表，恢复合并成一个事件。 */
export class MarketClockStore {
  private snapshot = initialSnapshot(Date.now());
  private readonly listeners = new Set<() => void>();
  private timer: number | null = null;
  private observing = false;
  private lastObservedAt = this.snapshot.nowMs;

  getSnapshot = (): MarketClockSnapshot => this.snapshot;
  getServerSnapshot = (): MarketClockSnapshot => this.snapshot;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    if (!this.observing) this.start();
    return () => {
      this.listeners.delete(listener);
      if (this.listeners.size === 0) this.stop();
    };
  };

  private visible(): boolean {
    return typeof document === "undefined" || document.visibilityState === "visible";
  }

  private start(): void {
    this.observing = true;
    const nowMs = Date.now();
    this.lastObservedAt = nowMs;
    this.snapshot = { ...initialSnapshot(nowMs), revision: this.snapshot.revision, refreshRevision: this.snapshot.refreshRevision };
    if (typeof document !== "undefined") document.addEventListener("visibilitychange", this.onVisibilityChange);
    if (this.visible()) this.arm(nowMs);
  }

  private stop(): void {
    this.clearTimer();
    if (typeof document !== "undefined") document.removeEventListener("visibilitychange", this.onVisibilityChange);
    this.observing = false;
  }

  private clearTimer(): void {
    if (this.timer !== null) window.clearTimeout(this.timer);
    this.timer = null;
  }

  private arm(nowMs: number): void {
    this.clearTimer();
    const next = nextMarketBoundaryAfter(nowMs);
    this.timer = window.setTimeout(this.onBoundary, Math.max(0, next.atMs - nowMs));
  }

  private publish(nowMs: number, boundary: MarketClockSnapshot["boundary"], refresh: boolean): void {
    const now = new Date(nowMs);
    this.snapshot = {
      nowMs,
      session: getMarketSessionState(now),
      shanghaiDate: shanghaiDateKey(now),
      revision: this.snapshot.revision + 1,
      refreshRevision: this.snapshot.refreshRevision + (refresh ? 1 : 0),
      boundary,
    };
    this.listeners.forEach((listener) => listener());
  }

  private onBoundary = (): void => {
    this.timer = null;
    if (!this.visible()) return;
    const nowMs = Date.now();
    const crossed = crossedBoundaries(this.lastObservedAt, nowMs);
    this.lastObservedAt = nowMs;
    if (!crossed.crossed) {
      this.arm(nowMs);
      return;
    }
    this.publish(nowMs, crossed.last, crossed.refresh);
    this.arm(nowMs);
  };

  private onVisibilityChange = (): void => {
    const nowMs = Date.now();
    if (!this.visible()) {
      this.lastObservedAt = nowMs;
      this.clearTimer();
      return;
    }
    const crossed = crossedBoundaries(this.lastObservedAt, nowMs);
    this.lastObservedAt = nowMs;
    this.publish(nowMs, "resume", crossed.refresh);
    this.arm(nowMs);
  };
}

export const marketClockStore = new MarketClockStore();

export function useMarketClock(store: MarketClockStore = marketClockStore): MarketClockSnapshot {
  return useSyncExternalStore(store.subscribe, store.getSnapshot, store.getServerSnapshot);
}
