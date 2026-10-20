import js from "@eslint/js";
import jsxA11y from "eslint-plugin-jsx-a11y";
import tseslint from "typescript-eslint";

/**
 * 本地铁律守卫(CI 门禁 · FRONTEND_DEV_GUIDE / FRONTEND_SPECS):
 *  - no-truncated-num-class:数值禁截断
 *  - no-raw-hex-color:禁 raw hex,强制语义 token(lookbehind 排除 Alpha#012 类名字)
 *  - no-direct-realtime-poll:禁页面直连 /quote/realtime,强制 QuoteCenter(仅拦 api 调用、放过 SourceBadge 标签)
 *  - no-as-api-shape:禁 `api.get(...) as T` 猜 shape,强制 zod 校验
 */
const HEX_COLOR = /(?<!\w)#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b/;
const isApiCall = (node) =>
  node?.type === "CallExpression" &&
  node.callee?.type === "MemberExpression" &&
  node.callee.object?.name === "api" &&
  ["get", "post", "put", "patch", "delete"].includes(node.callee.property?.name);

const localRules = {
  rules: {
    "no-truncated-num-class": {
      meta: {
        type: "problem",
        docs: { description: "Disallow truncating numeric typography classes." },
        messages: {
          noTruncatedNum:
            "数字不许截断:不要把 truncate 与 num-*/tabular 数值类同用,关键数值必须完整可读。",
        },
      },
      create(context) {
        const check = (value, node) => {
          if (typeof value !== "string") return;
          if (/\btruncate\b/.test(value) && /\bnum-[\w-]+/.test(value)) {
            context.report({ node, messageId: "noTruncatedNum" });
          }
        };
        return {
          Literal(node) {
            check(node.value, node);
          },
          TemplateElement(node) {
            check(node.value?.raw, node);
          },
        };
      },
    },
    "no-raw-hex-color": {
      meta: {
        type: "problem",
        docs: { description: "Disallow raw hex colors; use semantic tokens." },
        messages: { noRawHex: "禁 raw hex 颜色:用语义 token(bg-card/text-bull/tokens.css),勿码内硬编码 #rrggbb。" },
      },
      create(context) {
        const check = (value, node) => {
          if (typeof value === "string" && HEX_COLOR.test(value)) context.report({ node, messageId: "noRawHex" });
        };
        return {
          Literal(node) {
            check(node.value, node);
          },
          TemplateElement(node) {
            check(node.value?.raw, node);
          },
        };
      },
    },
    "no-direct-realtime-poll": {
      meta: {
        type: "problem",
        docs: { description: "Disallow direct /quote/realtime calls outside QuoteCenter." },
        messages: { noDirectPoll: "禁页面直连 /quote/realtime:实时行情统一走 QuoteCenter(useQuote/useQuotes 单源扇出)。" },
      },
      create(context) {
        return {
          CallExpression(node) {
            for (const arg of node.arguments) {
              if (arg.type === "Literal" && arg.value === "/quote/realtime") {
                context.report({ node, messageId: "noDirectPoll" });
              }
            }
          },
        };
      },
    },
    "no-typed-api-generic": {
      meta: {
        type: "problem",
        docs: { description: "In api hooks, forbid api.<method><ConcreteType>; use <unknown> + zod." },
        messages: {
          noTypedGeneric:
            "hooks 禁 api.{{method}}<具体业务类型>:契约唯一真相是 zod schema,不是 TS 泛型断言——写 <unknown> 再过 parseOr/parseStrict/unwrapList 校验(CT-01)。",
        },
      },
      create(context) {
        return {
          CallExpression(node) {
            if (!isApiCall(node)) return;
            const typeArgs = node.typeArguments ?? node.typeParameters; // typescript-eslint 新旧字段名
            const first = typeArgs?.params?.[0];
            if (first && first.type !== "TSUnknownKeyword") {
              context.report({ node, messageId: "noTypedGeneric", data: { method: node.callee.property.name } });
            }
          },
        };
      },
    },
    "no-as-api-shape": {
      meta: {
        type: "problem",
        docs: { description: "Disallow `as T` casts on api call results; validate shape with zod." },
        messages: { noAsApiShape: "禁 `api.xxx(...) as T` 猜 shape:API 边界用 zod(parseOr/unwrapList/parseStrict)校验。" },
      },
      create(context) {
        return {
          TSAsExpression(node) {
            let expr = node.expression;
            while (expr && (expr.type === "TSAsExpression" || expr.type === "AwaitExpression")) {
              expr = expr.expression ?? expr.argument;
            }
            if (isApiCall(expr)) context.report({ node, messageId: "noAsApiShape" });
          },
        };
      },
    },
  },
};

export const GLOBAL_IGNORES = Object.freeze([
  "dist/**",
  "build/**",
  "node_modules/**",
  "coverage/**",
  "playwright-report/**",
  "test-results/**",
  "e2e/**/*-snapshots/**",
  "screenshots/**", // 验收证据夹(截图 + 探针脚本工件),非源码
  "design/reference/**", // 冻结外部设计参考，不属于应用源码。
  "*.config.js",
  // F5:vite 加载 TS 配置的瞬态产物(vite.config.ts.timestamp-*.mjs),并行 vite 进程
  // 生成又即删,ESLint glob 吃进后读 ENOENT 直接崩——恒 ignore,不进 lint 面。
  "**/*.timestamp-*.mjs",
]);

export default [
  {
    ignores: GLOBAL_IGNORES,
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    // 仓内 node 工具脚本(如 scripts/web-vitals-runner.mjs、rerender-probe.mjs):跑在 node、含注入浏览器的探针函数,补两侧全局。
    files: ["scripts/**/*.mjs"],
    languageOptions: {
      globals: {
        process: "readonly",
        console: "readonly",
        window: "readonly",
        PerformanceObserver: "readonly",
        performance: "readonly",
        Request: "readonly",
        Response: "readonly",
        URL: "readonly",
        location: "readonly",
        document: "readonly",
      },
    },
  },
  {
    files: ["**/*.{ts,tsx}"],
    languageOptions: {
      parser: tseslint.parser,
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
    plugins: {
      "jsx-a11y": jsxA11y,
      local: localRules,
    },
    rules: {
      ...jsxA11y.configs.recommended.rules,
      "local/no-truncated-num-class": "error",
      "local/no-raw-hex-color": "error",
      "local/no-direct-realtime-poll": "error",
      "local/no-as-api-shape": "error",
      // 禁第二套图库:统一 SuperChart(lightweight-charts)/ visx 原语。
      "no-restricted-imports": ["error", { paths: [{ name: "recharts", message: "禁 recharts:图表统一 SuperChart(lightweight-charts);非时序条形走 visx。" }], patterns: ["recharts/*"] }],
      "@typescript-eslint/no-unused-vars": ["error", { argsIgnorePattern: "^_", varsIgnorePattern: "^_" }],
    },
    settings: {
      react: { version: "detect" },
    },
  },
  {
    // 活跃主文件 <300 行(告警:页面/视图/组件;数据 fixture、测试不计)。
    files: ["src/pages/**/*.tsx", "src/features/**/*.tsx", "src/components/**/*.tsx", "src/app/**/*.tsx"],
    rules: { "max-lines": ["warn", { max: 300, skipBlankLines: true, skipComments: true }] },
  },
  {
    // QuoteCenter 是 /quote/realtime 单源轮询的唯一合法处。
    files: ["src/api/quote-center.tsx"],
    rules: { "local/no-direct-realtime-poll": "off" },
  },
  {
    // CT-01(契约 E·读码维 §4.4):hooks 内 api 调用禁具体业务类型泛型(现状 0 命中,纯防回归)。
    files: ["src/api/hooks/**/*.{ts,tsx}"],
    rules: { "local/no-typed-api-generic": "error" },
  },
];
