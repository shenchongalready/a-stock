import { Skeleton } from "@/components/ui/DataBlock";

/** 路由 lazy 加载时的占位(块级骨架,不整页转圈)。RL-05:手搓 pulse → 统一 <Skeleton> 原语。 */
export function RouteFallback() {
  return (
    <div className="flex h-full items-center justify-center py-sp-8" role="status" aria-label="加载中">
      <Skeleton className="h-2 w-32" />
    </div>
  );
}
