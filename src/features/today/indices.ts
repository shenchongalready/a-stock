/** 今日指令条指数(PAGESPEC §1:6 指数)。ts_code 接 /quote/realtime;后端不serve则走五态。 */
export const INDICES: { code: string; name: string }[] = [
  { code: "000001.SH", name: "上证指数" },
  { code: "399001.SZ", name: "深证成指" },
  { code: "399006.SZ", name: "创业板指" },
  { code: "000688.SH", name: "科创 50" },
  { code: "899050.BJ", name: "北证 50" },
  { code: "000905.SH", name: "中证 500" },
];
export const INDEX_CODES = INDICES.map((i) => i.code);
