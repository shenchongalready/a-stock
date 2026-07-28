/**
 * A2:来源值显示词表——已知枚举 → 中文;未知「代码形」值(下划线/全大写)→ 灰色代码体 fallback,
 * 禁裸枚举显眼直渲(如真库种子脏值 `TEST`、抓取路枚举 `symbol_header`);中文/媒体名直渲。
 * 词表只收语义确证的枚举(不猜),新枚举随契约确认逐个补。
 */
const KNOWN_SOURCE: Record<string, string> = {
  targeted_fetch: "定向抓取", // K-5:候选池/持仓定向抓取
};

export interface SourceDisplay {
  text: string;
  /** true = 未知代码形值,渲染层用灰色代码体弱化。 */
  code: boolean;
}

export function sourceDisplay(value?: string | null): SourceDisplay | null {
  const s = (value ?? "").trim();
  if (!s) return null;
  const known = KNOWN_SOURCE[s.toLowerCase()];
  if (known) return { text: known, code: false };
  if (/^[A-Za-z0-9_.-]+$/.test(s) && (s.includes("_") || s === s.toUpperCase())) return { text: s, code: true };
  return { text: s, code: false };
}
