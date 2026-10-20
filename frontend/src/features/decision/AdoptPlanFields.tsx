import type { Dispatch, SetStateAction } from "react";
import { Badge } from "@/components/ui/Badge";
import { Field, Input, Select } from "@/components/ui/Input";
import { Num } from "@/components/ui/Num";
import type { AdoptFrom } from "./AdoptPlanDialog";

const DIRECTIONS = [
  { value: "BUY", label: "买入" },
  { value: "SELL", label: "卖出" },
  { value: "ADD", label: "加仓" },
  { value: "REDUCE", label: "减仓" },
] as const;
export type AdoptDirection = (typeof DIRECTIONS)[number]["value"];

interface AdoptPlanFieldsProps {
  adopt: AdoptFrom;
  direction: AdoptDirection;
  setDirection: Dispatch<SetStateAction<AdoptDirection>>;
  price: string;
  setPrice: Dispatch<SetStateAction<string>>;
  posPct: string;
  setPosPct: Dispatch<SetStateAction<string>>;
  stop: string;
  setStop: Dispatch<SetStateAction<string>>;
  target: string;
  setTarget: Dispatch<SetStateAction<string>>;
  rationale: string;
  setRationale: Dispatch<SetStateAction<string>>;
}

export function AdoptPlanFields(props: AdoptPlanFieldsProps) {
  return (
    <div className="flex flex-col gap-sp-3">
      <div className="flex flex-wrap items-center gap-sp-2 text-xs text-secondary">
        <Badge tone="neutral">{props.adopt.ts_code}</Badge>
        {props.adopt.confidence != null ? <span className="inline-flex items-center gap-sp-1">研判置信 <Num value={props.adopt.confidence} kind="pct" pctMode="ratio" signed={false} digits={0} /></span> : null}
        <span className="text-meta">引用与置信由后端自研判继承,不在此填。</span>
      </div>
      <Field label="方向(必选)">
        <Select value={props.direction} onChange={(event) => props.setDirection(event.target.value as AdoptDirection)} aria-label="方向">
          {DIRECTIONS.map((direction) => <option key={direction.value} value={direction.value}>{direction.label}({direction.value})</option>)}
        </Select>
      </Field>
      <div className="grid grid-cols-2 gap-sp-3">
        <Field label="计划价(可空)"><Input type="number" inputMode="decimal" value={props.price} onChange={(event) => props.setPrice(event.target.value)} className="num tabular-nums" /></Field>
        <Field label="目标仓位 %(可空)"><Input type="number" inputMode="decimal" value={props.posPct} onChange={(event) => props.setPosPct(event.target.value)} className="num tabular-nums" placeholder="如 15 = 15%" /></Field>
        <Field label="止损价(可空)"><Input type="number" inputMode="decimal" value={props.stop} onChange={(event) => props.setStop(event.target.value)} className="num tabular-nums" /></Field>
        <Field label="目标价(可空)"><Input type="number" inputMode="decimal" value={props.target} onChange={(event) => props.setTarget(event.target.value)} className="num tabular-nums" /></Field>
      </div>
      <Field label="补充理由(可空)">
        <Input value={props.rationale} onChange={(event) => props.setRationale(event.target.value)} placeholder="研判引用自动继承,此处仅补充" />
      </Field>
      <p className="text-[11px] text-meta">红线:仅生成模拟计划(DRAFT),绝不真实下单;执行确认另走「确认执行 · 模拟校验」。</p>
    </div>
  );
}
