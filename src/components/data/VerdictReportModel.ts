import type { Citation } from "@/api/schemas/citation";

function normalizeCitationPart(value: string | number | null | undefined): string {
  return value == null ? "" : String(value).trim().replace(/\s+/g, " ").toLowerCase();
}

function firstCitationPart(values: Array<string | number | null | undefined>): string {
  for (const value of values) {
    const normalized = normalizeCitationPart(value);
    if (normalized) return normalized;
  }
  return "";
}

export function citationIdentity(citation: Citation): string | null {
  const identifiers: Array<[string, string | number | null | undefined]> = [
    ["id", citation.id], ["object_asset_id", citation.object_asset_id], ["news_id", citation.news_id],
    ["raw_news_id", citation.raw_news_id], ["audit_id", citation.audit_id], ["url", citation.url],
  ];
  for (const [field, value] of identifiers) {
    const normalized = normalizeCitationPart(value);
    if (normalized) return `${field}:${normalized}`;
  }
  const subject = firstCitationPart([citation.title, citation.name, citation.summary]);
  const source = firstCitationPart([citation.source, citation.provider]);
  const time = firstCitationPart([citation.time, citation.date]);
  return subject || source || time ? `fallback:${subject}|${source}|${time}` : null;
}

export function visibleCitations(citations: Citation[], seen = new Set<string>()): Citation[] {
  const visible: Citation[] = [];
  for (const citation of citations) {
    const identity = citationIdentity(citation);
    if (!identity || seen.has(identity)) continue;
    seen.add(identity);
    visible.push(citation);
  }
  return visible;
}
