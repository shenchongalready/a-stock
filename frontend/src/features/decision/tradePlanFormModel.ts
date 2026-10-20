import { z } from "zod";

export type TradePlanFormField = "price" | "positionPercent" | "stop" | "target";
export type TradePlanFormErrors = Partial<Record<TradePlanFormField, string>>;
export type TradePlanFormResult<T> =
  | { success: true; data: T; errors: TradePlanFormErrors }
  | { success: false; errors: TradePlanFormErrors };

interface PriceInputs {
  price: string;
  stop: string;
  target: string;
}

interface AdoptInputs extends PriceInputs {
  positionPercent: string;
}

function numericText<T extends null | undefined>(label: string, options: { empty: T; allowZero: boolean; max?: number }) {
  return z.string().trim().superRefine((value, context) => {
    if (value === "") return;
    const parsed = Number(value);
    if (!Number.isFinite(parsed)) {
      context.addIssue({ code: "custom", message: `${label}必须是有限数字` });
    } else if (options.allowZero ? parsed < 0 : parsed <= 0) {
      context.addIssue({ code: "custom", message: `${label}${options.allowZero ? "不能小于 0" : "必须大于 0"}` });
    } else if (options.max != null && parsed > options.max) {
      context.addIssue({ code: "custom", message: `${label}不能超过 ${options.max}` });
    }
  }).transform((value): number | T => value === "" ? options.empty : Number(value));
}

const adoptSchema = z.object({
  price: numericText("计划价", { empty: null, allowZero: true }),
  positionPercent: numericText("目标仓位 %", { empty: null, allowZero: true, max: 100 }),
  stop: numericText("止损价", { empty: null, allowZero: true }),
  target: numericText("目标价", { empty: null, allowZero: true }),
}).transform((value) => ({
  plan_price: value.price,
  position_pct: value.positionPercent == null ? null : value.positionPercent / 100,
  stop_loss_price: value.stop,
  take_profit_price: value.target,
}));

const adjustSchema = z.object({
  price: numericText("计划价", { empty: undefined, allowZero: true }),
  stop: numericText("止损价", { empty: undefined, allowZero: true }),
  target: numericText("目标价", { empty: undefined, allowZero: true }),
}).transform((value) => {
  const patch: { plan_price?: number; stop_loss_price?: number; take_profit_price?: number } = {};
  if (value.price !== undefined) patch.plan_price = value.price;
  if (value.stop !== undefined) patch.stop_loss_price = value.stop;
  if (value.target !== undefined) patch.take_profit_price = value.target;
  return patch;
});

const confirmSchema = z.object({
  price: numericText("委托价", { empty: null, allowZero: false }),
  stop: numericText("止损", { empty: null, allowZero: false }),
  target: numericText("目标", { empty: null, allowZero: false }),
}).transform((value) => ({ price: value.price, stop_loss: value.stop, take_profit: value.target }));

function parseForm<T>(schema: z.ZodType<T>, input: unknown): TradePlanFormResult<T> {
  const parsed = schema.safeParse(input);
  if (parsed.success) return { success: true, data: parsed.data, errors: {} };
  const errors: TradePlanFormErrors = {};
  for (const issue of parsed.error.issues) {
    const field = issue.path[0];
    if (typeof field === "string" && errors[field as TradePlanFormField] == null) {
      errors[field as TradePlanFormField] = issue.message;
    }
  }
  return { success: false, errors };
}

export const parseAdoptTradePlanForm = (input: AdoptInputs) => parseForm(adoptSchema, input);
export const parseAdjustTradePlanForm = (input: PriceInputs) => parseForm(adjustSchema, input);
export const parseConfirmTradePlanForm = (input: PriceInputs) => parseForm(confirmSchema, input);
