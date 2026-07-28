# api/schemas — zod 边界(按域)

每个端点响应一份 zod schema,`z.infer` 出 TS 类型(不手写两套漂移)。全端点 `safeParse` + 容错回退。
字段 shape 照 `../../../../docs/backend/FE-HANDOFF-026-contract-snapshot.md` Part B。按域分文件(reports/quant/portfolio/...)。

> P1 建。禁页面内重复 parse;禁 `as T` 绕 zod。
