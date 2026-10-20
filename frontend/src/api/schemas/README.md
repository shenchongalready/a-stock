# api/schemas — zod 边界(按域)

每个端点响应一份 zod schema,`z.infer` 出 TS 类型(不手写两套漂移)。全端点 `safeParse` + 容错回退。
路由 method/path 身份以 `../../../contracts/backend/api-route-manifest.json` 为准；该 manifest 不是字段级 schema 真相。
字段 shape 由各域 zod schema、对应 fixture/test、Backend 当前 OpenAPI 与正式契约交接共同验证；按域分文件(reports/quant/portfolio/...)。

> P1 建。禁页面内重复 parse;禁 `as T` 绕 zod。
