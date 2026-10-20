import { cn } from "@/lib/cn";
import { DASH, formatPrice, formatPct, formatLargeNumber, formatCode, type PctMode } from "@/lib/format";

/**
 * kind 与缩写口径(§2.5 签名复评 2026-07-11 裁定,规则写死在此):
 * **货币精确类(总资产/可用现金/持仓市值/盈亏/成交价/金额)一律 `price`(全值千分位,不缩写)**;
 * **`large`(万/亿缩写)只用于量级类(成交量/成交额/热度/总市值/换手额/资金净额)**。同一条带禁混用。
 */
export type NumKind = "price" | "pct" | "large" | "int" | "code" | "plain";
/** warn/info = 状态语义档(§2.3 估值色红线:估值/风险判断禁涨跌色系,偏贵=warn 琥珀/低估=info 蓝)。 */
export type NumTone = "auto" | "none" | "bull" | "bear" | "muted" | "warn" | "info";

/**
 * 现价/价格类的方向上色(铁律):现价是绝对正值,**禁 `tone="auto"`**(auto 按数值正负判向→现价恒红、与红涨绿跌矛盾)。
 * 传入当日涨跌方向(`pct_chg` 或 `chg`)→ 涨红/跌绿/平或无值中性。`auto` 仅用于本身带正负的量(涨跌额/幅/盈亏/净额)。
 */
export function priceTone(direction: number | null | undefined): NumTone {
  if (direction == null || Number.isNaN(direction) || direction === 0) return "none";
  return direction > 0 ? "bull" : "bear";
}

interface NumProps {
  value: number | string | null | undefined;
  kind?: NumKind;
  /** kind="pct" 必须显式给(ratio:0.05→5% / percent:5→5%),避免歧义。 */
  pctMode?: PctMode;
  digits?: number;
  /**
   * auto = 红涨绿跌按**数值符号**上色;bull/bear 固定;muted 弱化;none 继承。
   * ⚠️ 铁律:**现价/价格类(绝对正值)禁 `tone="auto"`**——auto 按符号判向、现价恒正→恒红,与红涨绿跌矛盾。
   * 现价用 `tone={priceTone(pct_chg)}` 按**当日涨跌方向**上色;`auto` 仅用于本身带正负的量(涨跌额/幅/盈亏/净额)。
   */
  tone?: NumTone;
  /**
   * 签名色豁免(F3 双 token,字号线见 tokens.css 头):默认涨跌 emit `text-bull-text`/`text-bear-text`
   * (加深·AA 4.5:1,覆盖小字主体:<24px 常规 / <18.66px 粗)。**大字号**(≥24px / ≥18.66px 粗,如
   * hero 现价、StatCell text-2xl 主数,按图形 3:1 线)与**深底(bg-dark 卡)上下文**(-text 在深底不达标,
   * 签名色反而 ≥4.8)传 `sig` → emit 鲜签名色 `text-bull`/`text-bear`。
   */
  sig?: boolean;
  signed?: boolean;
  className?: string;
  title?: string;
}

/**
 * 数字原语(铁律):等宽 `tabular-nums`、右对齐、**不截断**、title 全精度、null→破折号。
 * 涨跌走语义 token(红涨绿跌),禁组件内硬编码方向 / raw hex。
 */
export function Num({ value, kind = "plain", pctMode, digits, tone = "none", sig = false, signed = true, className, title }: NumProps) {
  const numeric = typeof value === "number" ? value : value == null || value === "" ? null : Number(value);
  const invalid = numeric != null && Number.isNaN(numeric);

  let text: string;
  switch (kind) {
    case "price":
      text = formatPrice(numeric, digits ?? 2);
      break;
    case "pct":
      text = formatPct(numeric, { mode: pctMode ?? "percent", digits: digits ?? 2, signed });
      break;
    case "large":
      text = formatLargeNumber(numeric, digits ?? 2);
      break;
    case "int":
      text = numeric == null || invalid ? DASH : numeric.toLocaleString("zh-CN", { maximumFractionDigits: 0 });
      break;
    case "code":
      text = formatCode(value == null ? null : String(value));
      break;
    default:
      // plain:传了 digits 且为有限数值 → 限精度(避免真环境长浮点 12.176279… dump);否则原样(保 code/整数/字符串)。
      text =
        value == null || value === ""
          ? DASH
          : digits != null && numeric != null && !invalid
            ? numeric.toFixed(digits)
            : String(value);
  }

  // F3 双 token:默认小字号 AA 文本色;sig=大字号/深底豁免走鲜签名色(字号线见 tokens.css 头)。
  const bullCls = sig ? "text-bull" : "text-bull-text";
  const bearCls = sig ? "text-bear" : "text-bear-text";
  const toneClass =
    tone === "auto"
      ? numeric == null || invalid || numeric === 0
        ? "text-primary"
        : numeric > 0
          ? bullCls
          : bearCls
      : tone === "bull"
        ? bullCls
        : tone === "bear"
          ? bearCls
          : tone === "muted"
            ? "text-meta"
            : tone === "warn"
              ? "text-warn"
              : tone === "info"
                ? "text-info"
                : "";

  const fullTitle = title ?? (numeric != null && !invalid ? String(value) : undefined);

  return (
    <span className={cn("num tabular-nums whitespace-nowrap", toneClass, className)} title={fullTitle}>
      {text}
    </span>
  );
}
