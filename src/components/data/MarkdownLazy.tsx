import { lazy, Suspense } from "react";

const Inner = lazy(() => import("./Markdown").then((m) => ({ default: m.Markdown })));

/** F-P1-3:markdown 链 chunk 加载中的文本骨架(定高行,不致 CLS);命名导出供 Ladle 占位态快照。 */
export function MarkdownFallback() {
  return (
    <div className="flex flex-col gap-sp-2 py-sp-2" aria-label="内容加载中" role="status">
      {["w-2/3", "w-full", "w-5/6"].map((w, i) => (
        <div key={i} className={`h-4 animate-pulse rounded-chip bg-skeleton ${w}`} aria-hidden />
      ))}
    </div>
  );
}

/**
 * Markdown 的 code-split 外壳(FE-PERF-CODESPLIT·签名与 Markdown 一致·只改「怎么加载」):
 * react-markdown + remark/rehype 链(~48KB gzip)出首屏 bundle;正文 chunk 就绪再渲。
 */
export function Markdown(props: { children: string; className?: string }) {
  return (
    <Suspense fallback={<MarkdownFallback />}>
      <Inner {...props} />
    </Suspense>
  );
}
