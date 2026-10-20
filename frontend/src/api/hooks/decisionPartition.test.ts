import { describe, expect, it } from "vitest";
import * as facade from "./decision";
import * as actionQueue from "./decisionActionQueue";
import * as alerts from "./decisionAlerts";
import * as analysis from "./decisionAnalysis";
import * as tradePlans from "./decisionTradePlans";
import * as schemaFacade from "../schemas/decision";
import * as actionQueueSchemas from "../schemas/decisionActionQueue";
import * as alertSchemas from "../schemas/decisionAlerts";
import * as analysisSchemas from "../schemas/decisionAnalysis";
import * as tradePlanSchemas from "../schemas/decisionTradePlans";

describe("Decision compatibility facade", () => {
  it("hooks 只转发四个领域的原始出口", () => {
    expect(facade.useActionQueue).toBe(actionQueue.useActionQueue);
    expect(facade.useCreateAlertRule).toBe(alerts.useCreateAlertRule);
    expect(facade.useTradePlans).toBe(tradePlans.useTradePlans);
    expect(facade.useBiasAnalysisFlow).toBe(analysis.useBiasAnalysisFlow);
    expect(facade.TRADE_JOURNAL_UPLOAD_TIMEOUT_MS).toBe(120_000);
  });

  it("schemas 只转发四个领域的原始出口", () => {
    expect(schemaFacade.actionQueueItemSchema).toBe(actionQueueSchemas.actionQueueItemSchema);
    expect(schemaFacade.alertRuleSchema).toBe(alertSchemas.alertRuleSchema);
    expect(schemaFacade.tradePlanSchema).toBe(tradePlanSchemas.tradePlanSchema);
    expect(schemaFacade.biasAnalysisSchema).toBe(analysisSchemas.biasAnalysisSchema);
  });
});
