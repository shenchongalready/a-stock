import { describe, it, expect } from "vitest";
import type { z } from "zod";
import * as fx from "./fixtures";
import * as lab from "./lab-fixtures";
import { reportRowSchema, reportDetailSchema, reportListWithFirstDetailSchema } from "../schemas/reports";
import { quantFactorCatalogSchema } from "../schemas/quant";
import { portfolioValuationSchema } from "../schemas/portfolio";
import { factorConclusionsSchema, recommendationRowSchema, recommendationStatsSchema } from "../schemas/research";
import { reportReadinessSchema } from "../schemas/reportReadiness";
import { financialIndicatorRowSchema } from "../schemas/financial";
import { realtimeQuoteSchema } from "../schemas/quotes";

/** 契约守卫:fixture(按 FE-HANDOFF-026 造)必须过对应 zod,否则 = 契约漂移。 */
const cases: Array<[string, z.ZodTypeAny, unknown]> = [
  ["reportRow", reportRowSchema, fx.reportRowFixture],
  ["reportDetail", reportDetailSchema, fx.reportDetailFixture],
  ["reportRetracted", reportDetailSchema, fx.reportRetractedFixture],
  ["reportListWithFirstDetail", reportListWithFirstDetailSchema, lab.reportsWithFirstDetailFixture],
  ["quantFactorCatalog", quantFactorCatalogSchema, fx.quantFactorCatalogFixture],
  ["portfolioValuation", portfolioValuationSchema, fx.portfolioValuationFixture],
  ["factorConclusions", factorConclusionsSchema, fx.factorConclusionsFixture],
  ["recommendationRow", recommendationRowSchema, fx.recommendationRowFixture],
  ["recommendationStats", recommendationStatsSchema, fx.recommendationStatsFixture],
  ["reportReadiness", reportReadinessSchema, fx.reportReadinessFixture],
  ["financialIndicator", financialIndicatorRowSchema, fx.financialIndicatorFixture],
  ["realtimeQuote", realtimeQuoteSchema, fx.realtimeQuoteFixture],
];

describe("契约 fixture 过 zod(防漂移)", () => {
  it.each(cases)("%s", (_name, schema, fixture) => {
    const r = schema.safeParse(fixture);
    expect(r.success).toBe(true);
  });
});
