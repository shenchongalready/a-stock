import { Badge } from "@/components/ui/Badge";
import { cn } from "@/lib/cn";

const MAX_VISIBLE_INDUSTRIES = 3;

export function normalizeRelatedIndustries(industries?: readonly string[] | null): string[] {
  const seen = new Set<string>();
  const normalized: string[] = [];
  for (const value of industries ?? []) {
    const industry = value.trim();
    if (!industry || seen.has(industry)) continue;
    seen.add(industry);
    normalized.push(industry);
  }
  return normalized;
}

/** Static, neutral industry evidence. It never implies direction or navigation. */
export function RelatedIndustryChips({
  industries,
  className,
}: {
  industries?: readonly string[] | null;
  className?: string;
}) {
  const normalized = normalizeRelatedIndustries(industries);
  if (normalized.length === 0) return null;

  const visible = normalized.slice(0, MAX_VISIBLE_INDUSTRIES);
  const remaining = normalized.slice(MAX_VISIBLE_INDUSTRIES);
  return (
    <ul
      aria-label={`相关行业：${normalized.join("、")}`}
      className={cn("flex min-w-0 max-w-full flex-wrap items-center gap-sp-1", className)}
    >
      {visible.map((industry) => (
        <li key={industry} title={industry} className="min-w-0 max-w-full">
          <Badge tone="neutral" className="max-w-full px-sp-1 py-0.5 text-[10px] font-normal">
            <span className="min-w-0 truncate">{industry}</span>
          </Badge>
        </li>
      ))}
      {remaining.length > 0 ? (
        <li
          title={remaining.join("、")}
          aria-label={`另外 ${remaining.length} 个相关行业：${remaining.join("、")}`}
        >
          <Badge tone="info" className="px-sp-1 py-0.5 text-[10px] font-normal">+{remaining.length}</Badge>
        </li>
      ) : null}
    </ul>
  );
}
