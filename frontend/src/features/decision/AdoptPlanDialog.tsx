import { useState } from "react";
import { ClipboardCheck } from "lucide-react";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { useCreateTradePlan } from "@/api/hooks/decision";
import { AdoptPlanFields, type AdoptDirection } from "./AdoptPlanFields";
import { useSingleFlight } from "@/lib/useSingleFlight";
import { parseAdoptTradePlanForm, type TradePlanFormErrors } from "./tradePlanFormModel";
import { TradePlanFieldErrors } from "./TradePlanPriceFields";

/** SymbolVerdict 采纳 CTA 经 location.state 携带的入参(FE-F101 ①)。 */
export interface AdoptFrom {
  ts_code: string;
  source_report_id: number;
  confidence?: number | null;
}

/**
 * FE-F101 ①采纳闭环:研判「采纳为决策卡」跳转后的建卡表单。预填 ts_code/source_report_id/
 * 置信(展示);方向必选;价格/仓位/理由可空。★引用与置信由后端自 report 继承,前端不传
 * (传了=用前端快照覆盖权威值);仓位输入为百分数、提交 ÷100(position_pct 契约 0–1 小数)。
 * 执行边界:建的是模拟计划(DRAFT),绝不下单。
 */
export function AdoptPlanDialog({ adopt, open, onClose }: { adopt: AdoptFrom; open: boolean; onClose: () => void }) {
  const create = useCreateTradePlan();
  const [direction, setDirection] = useState<AdoptDirection>("BUY");
  const [price, setPrice] = useState("");
  const [posPct, setPosPct] = useState("");
  const [stop, setStop] = useState("");
  const [target, setTarget] = useState("");
  const [rationale, setRationale] = useState("");
  const [errors, setErrors] = useState<TradePlanFormErrors>({});
  const { run: runSingleFlight } = useSingleFlight();
  const close = () => {
    setErrors({});
    onClose();
  };

  const submit = () => {
    const parsed = parseAdoptTradePlanForm({ price, positionPercent: posPct, stop, target });
    if (!parsed.success) {
      setErrors(parsed.errors);
      return Promise.resolve();
    }
    setErrors({});
    return runSingleFlight("adopt-plan-submit", () => create
      .mutateAsync({
        ts_code: adopt.ts_code,
        direction,
        source_report_id: adopt.source_report_id,
        ...parsed.data,
        rationale: rationale === "" ? null : rationale,
      })
      .then(close)
      .catch(() => undefined));
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (!o) close();
      }}
      title={`采纳研判 · 建决策卡`}
      description={`${adopt.ts_code} · 来源研判 #${adopt.source_report_id}`}
      footer={
        <>
          <Button variant="secondary" size="sm" onClick={close}>
            取消
          </Button>
          <Button variant="primary" size="sm" disabled={create.isPending} onClick={submit}>
            <ClipboardCheck size={14} aria-hidden /> {create.isPending ? "建卡中…" : "建卡(仅模拟)"}
          </Button>
        </>
      }
    >
      <AdoptPlanFields
        adopt={adopt} direction={direction} setDirection={setDirection}
        price={price} setPrice={setPrice} posPct={posPct} setPosPct={setPosPct}
        stop={stop} setStop={setStop} target={target} setTarget={setTarget}
        rationale={rationale} setRationale={setRationale}
      />
      <TradePlanFieldErrors errors={errors} />
    </Dialog>
  );
}
