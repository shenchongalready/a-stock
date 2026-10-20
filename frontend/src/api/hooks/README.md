# api/hooks — React Query typed hooks(按域)

一端点一 hook(`useXxx`),内部走 `api` client + 对应 zod schema 解析 + 容错回退。
`staleTime` 分档(行情 5–15s、研报/分析分钟级、运维更长);`refetchIntervalInBackground:false`。
写操作走 mutation + 乐观/悲观 + invalidate(失效图见 FRONTEND_SPECS ③)。

> P1 建。禁页面内重复 fetch;实时行情走报价中心(`../quote-center.tsx`),不在此重复轮询。
