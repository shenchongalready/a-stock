/**
 * 业务语义小谓词(T1-04 收编;只收编同义实现,词表不同的 tone 分类器不并)。
 */

/** 量纲归一:>1 视为百分数 → /100 成 ratio(4 处逐字节同)。 */
export const toRatio = (v?: number | null) => (v == null ? null : v > 1 ? v / 100 : v);

/**
 * 交易方向:买/加仓类。4 处 const 收编,词表取并集(LabRecs 版原缺「加」,并集后「加仓」正确归 buy);
 * 另两处方向徽标内联(PriorityDecisions/DecisionJournal)同义一并消费。
 */
export const isBuy = (v?: string | null) => !!v && /买|buy|long|增|加/i.test(v);

/**
 * URLBUG-R2 ①:补录成交方向 → 后端 canonical side(POST /investment-accounts/{id}/trades 收 "BUY"|"SELL",
 * 真核:side 缺→422)。中文/别名在此归一(复用 isBuy 并集词表);非买词一律 SELL(调用方 Select 二元值域)。
 */
export const toTradeSide = (direction?: string | null): "BUY" | "SELL" => (isBuy(direction) ? "BUY" : "SELL");

/**
 * FE-F3 P1-05:预警两字段语义分家,精确枚举匹配(读 alert_rule/helpers.py 定):
 * `status`∈{ACTIVE,PAUSED,TRIGGERED,EXPIRED}——真触发 = TRIGGERED;
 * `evaluation_status`∈{WIRED,MODELED_NOT_WIRED}——**能力接入态,零触发信息**(触发数不可拿它算)。
 * 原 isTriggered substring 词表(/触发|hit|MAJOR|…/)会把「待触发」判真、把 evaluation_status
 * 当触发源,两误判一并废;唯二消费者(DecisionSummary/DecisionAlerts)已切本对谓词。
 */
export const isAlertTriggered = (status?: string | null) => status === "TRIGGERED";
export const isWired = (evaluationStatus?: string | null) => evaluationStatus === "WIRED";

/** 锚点滚动到区块(StageNav 三处 `go` 收编)。 */
export const scrollToSection = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
