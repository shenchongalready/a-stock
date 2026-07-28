import { useEffect, useRef, useState, type ReactNode } from "react";
import { Skeleton } from "@/components/ui/DataBlock";

/**
 * 一次进入视口后保持 mounted,避免滚回时卸载并重复请求。
 * rootMargin 参数化(FE-PERF rootMargin 微车):默认 "400px 0px" 滚动预取(Today/Ops 消
 * 「滚到才转圈」);首屏预算敏感页(LabPage)传 "0px" 关预取——400px 预取会把折下首区
 * 拉进首屏请求预算。
 */
export function useInViewport<T extends HTMLElement>(rootMargin = "400px 0px") {
  const ref = useRef<T>(null);
  const [inView, setInView] = useState(false);

  useEffect(() => {
    if (inView) return;
    const node = ref.current;
    if (!node) return;
    if (typeof IntersectionObserver === "undefined") {
      setInView(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) setInView(true);
      },
      { rootMargin, threshold: 0 },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [inView, rootMargin]);

  return { ref, inView };
}

export function LazyMountSkeleton({ label, minHeight = 180 }: { label: string; minHeight?: number }) {
  return (
    <div
      role="status"
      aria-label={`${label}等待进入视口`}
      className="flex flex-col gap-sp-3 rounded-card border border-line bg-card p-sp-4"
      style={{ minHeight }}
    >
      <div className="flex items-center justify-between gap-sp-3">
        <Skeleton className="h-5 w-32" />
        <span className="text-xs text-meta">滚动至此后加载</span>
      </div>
      <Skeleton className="h-16 w-full" />
      <Skeleton className="h-4 w-3/4" />
      <Skeleton className="h-4 w-1/2" />
    </div>
  );
}

/** children 未进入视口前完全不 mount,所以其数据 hooks 不会发请求。 */
export function LazyMount({ children, label, rootMargin }: { children: ReactNode; label: string; rootMargin?: string }) {
  const { ref, inView } = useInViewport<HTMLDivElement>(rootMargin);
  return (
    <div ref={ref} data-lazy-mount={label} data-lazy-state={inView ? "mounted" : "placeholder"}>
      {inView ? children : <LazyMountSkeleton label={label} />}
    </div>
  );
}
