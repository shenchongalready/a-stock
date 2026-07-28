import { CitationChip } from "./CitationChip";
import { Markdown } from "./Markdown";

/** FE-AUDIT-017A：定位按钮 / 安全外链 / 坏 URL 静态三态与 Markdown 降级。 */
export const States = () => (
  <div className="mx-auto flex w-full max-w-3xl flex-col gap-sp-4 bg-page p-sp-4">
    <section className="rounded-card border border-line bg-card p-sp-4">
      <h2 className="mb-sp-3 text-sm font-medium text-primary">证据引用动作真义</h2>
      <div className="flex flex-wrap gap-sp-2">
        <CitationChip citation={{ title: "定位到证据段", url: "https://source.example/located" }} onLocate={() => undefined} />
        <CitationChip citation={{ title: "打开来源原文", url: "https://source.example/report/7" }} />
        <CitationChip citation={{ title: "无可用来源", url: "javascript:alert(1)" }} />
      </div>
    </section>
    <section className="rounded-card border border-line bg-card p-sp-4">
      <h2 className="mb-sp-2 text-sm font-medium text-primary">Markdown 链接净化</h2>
      <Markdown>{"[安全来源](https://source.example/a) 可打开；[危险来源](javascript:alert(1)) 仅保留文本，正文继续显示。"}</Markdown>
    </section>
  </div>
);
