export type NewsSentimentTone = "bull" | "bear" | "neutral";

const BULLISH_TERMS = ["利多", "利好", "正面", "乐观", "看多", "偏多", "positive", "bull"] as const;
const BEARISH_TERMS = ["利空", "负面", "悲观", "看空", "偏空", "negative", "bear"] as const;

/** NewsRow.sentiment 的领域单一真相；固定词表、大小写与首尾空白稳定。 */
export function newsSentimentTone(value?: string | null): NewsSentimentTone {
  const normalized = value?.trim().toLowerCase();
  if (!normalized) return "neutral";
  if (BULLISH_TERMS.some((term) => normalized.includes(term))) return "bull";
  if (BEARISH_TERMS.some((term) => normalized.includes(term))) return "bear";
  return "neutral";
}
