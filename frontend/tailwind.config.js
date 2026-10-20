import containerQueries from "@tailwindcss/container-queries";

/**
 * Tailwind theme = token 桥接层(token 三层之第三层)。
 * 真相在 src/styles/tokens.css 的 CSS 变量;这里只把变量映射成 Tailwind 工具类。
 * 用 bg-card / text-meta / text-bull / border-line / p-sp-3 / rounded-card 等,
 * 禁页面散落 raw hex 或随手 px(见 FRONTEND_DEV_GUIDE §2 / §2.5)。
 * 将来要暗色 = 改 tokens.css 一处变量,这里不动。
 */
/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        // 表面 / 层级
        page: "var(--bg-page)",
        card: "var(--bg-card)",
        sunken: "var(--bg-sunken)",
        frost: "var(--bg-frost)",
        dark: {
          DEFAULT: "var(--bg-dark)",
          hover: "var(--bg-dark-hover)",
        },
        // 边框 / 分隔线
        line: "var(--border-card)",
        hairline: "var(--border-hairline)",
        // 文字层级
        primary: "var(--text-primary)",
        secondary: "var(--text-secondary)",
        meta: "var(--text-meta)",
        "on-dark": "var(--text-on-dark)",
        "on-dark-2": "var(--text-on-dark-2)",
        "on-dark-3": "var(--text-on-dark-3)",
        // 涨跌(红涨绿跌,铁律;双 token:DEFAULT=签名色(填充/大字号)、text=小字号文本 AA,规则见 tokens.css 头)
        bull: {
          DEFAULT: "var(--bull)",
          text: "var(--bull-text)",
        },
        bear: {
          DEFAULT: "var(--bear)",
          text: "var(--bear-text)",
        },
        // 状态 / 品牌
        live: {
          DEFAULT: "var(--live)",
          bright: "var(--live-bright)",
          muted: "var(--live-muted)",
        },
        brand: {
          DEFAULT: "var(--brand)",
          hover: "var(--brand-hover)",
        },
        info: "var(--info)",
        warn: "var(--warn)",
        scrim: "var(--scrim)",
        "error-surface": "var(--surface-error)",
        "bull-surface": "var(--surface-bull)",
        "bear-surface": "var(--surface-bear)",
        "warn-surface": "var(--surface-warn)",
        skeleton: "var(--skeleton)",
        // 生命周期徽标(FE-4 D-8,semantic 6 态;LifecycleBadge 专用)
        "lifecycle-candidate": "var(--badge-lifecycle-candidate)",
        "lifecycle-verifying": "var(--badge-lifecycle-verifying)",
        "lifecycle-verified": "var(--badge-lifecycle-verified)",
        "lifecycle-decided": "var(--badge-lifecycle-decided)",
        "lifecycle-holding": "var(--badge-lifecycle-holding)",
        "lifecycle-archived": "var(--badge-lifecycle-archived)",
      },
      spacing: {
        "sp-1": "var(--sp-1)",
        "sp-2": "var(--sp-2)",
        "sp-3": "var(--sp-3)",
        "sp-4": "var(--sp-4)",
        "sp-5": "var(--sp-5)",
        "sp-6": "var(--sp-6)",
        "sp-7": "var(--sp-7)",
        "sp-8": "var(--sp-8)",
      },
      borderRadius: {
        card: "var(--radius-card)",
        btn: "var(--radius-btn)",
        chip: "var(--radius-chip)",
      },
      fontFamily: {
        sans: "var(--font-sans)",
        mono: "var(--font-mono)",
      },
      fontVariantNumeric: {
        tabular: "tabular-nums",
      },
      boxShadow: {
        "elev-0": "var(--elev-0)",
        "elev-1": "var(--elev-1)",
        "elev-2": "var(--elev-2)",
        "elev-focus": "var(--elev-focus)",
      },
    },
  },
  plugins: [containerQueries],
};
