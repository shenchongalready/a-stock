import { Link2 } from "lucide-react";
import { cn } from "@/lib/cn";
import { safeExternalUrl } from "@/lib/safeExternalUrl";
import { citationLabel, type Citation } from "@/api/schemas/citation";

/**
 * 引用 chip(SPECS ⑧):显人话标题,点击定位到证据(object_asset/news)。
 * 无引用不应渲染断言(调用方保证);本组件只渲染存在的引用。
 */
export function CitationChip({
  citation,
  onLocate,
  className,
}: {
  citation: Citation;
  onLocate?: (citation: Citation) => void;
  className?: string;
}) {
  const label = citationLabel(citation);
  const safeUrl = safeExternalUrl(citation.url);
  const title = citation.source ?? safeUrl ?? label;
  const chipClassName = cn(
    "inline-flex max-w-[14rem] items-center gap-sp-1 rounded-chip bg-sunken px-sp-2 py-sp-1 text-xs text-secondary",
    onLocate || safeUrl ? "transition-colors hover:bg-page" : undefined,
    className,
  );
  const content = (
    <>
      <Link2 size={11} aria-hidden className="shrink-0 text-meta" />
      <span className="truncate">{label}</span>
    </>
  );

  if (onLocate) return (
    <button
      type="button"
      onClick={() => onLocate(citation)}
      title={title}
      className={chipClassName}
    >
      {content}
    </button>
  );

  if (safeUrl) return (
    <a href={safeUrl} target="_blank" rel="noopener noreferrer" title={title} className={chipClassName}>
      {content}
    </a>
  );

  return <span title={title} className={chipClassName}>{content}</span>;
}
