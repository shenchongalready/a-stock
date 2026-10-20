import type { TradePlanFormErrors } from "./tradePlanFormModel";

/** 三个 Decision 价格窗共用的可访问字段错误列表；不拥有输入、提交或弹窗生命周期。 */
export function TradePlanFieldErrors({ errors }: { errors: TradePlanFormErrors }) {
  const messages = Object.values(errors).filter((message): message is string => typeof message === "string");
  if (messages.length === 0) return null;
  return (
    <ul role="alert" aria-label="价格字段校验错误" className="flex flex-col gap-sp-1 rounded-card bg-error-surface px-sp-3 py-sp-2 text-xs text-bull-text">
      {messages.map((message) => <li key={message}>{message}</li>)}
    </ul>
  );
}
