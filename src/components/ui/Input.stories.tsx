import { Field, Input, Select, Textarea } from "./Input";

/** P0-2 全态展板:三尺寸/Field 标签+错误/禁用/select/textarea/暗卡变体。 */
export const InputStates = () => (
  <div className="flex w-[420px] flex-col gap-sp-3 bg-page p-sp-4">
    <Field label="标准 md(带标签)">
      <Input placeholder="600519.SH" className="num" />
    </Field>
    <Field label="小号 sm(密表/行内)">
      <Input uiSize="sm" placeholder="入池理由(可选)" />
    </Field>
    <Field label="登录 lg(46px · ring)" labelClassName="text-[12.5px] font-medium text-secondary" className="gap-sp-2">
      <Input uiSize="lg" placeholder="you@example.com" />
    </Field>
    <Field label="错误态" error="必填:代码不能为空">
      <Input placeholder="600519.SH" className="num" />
    </Field>
    <Field label="禁用态">
      <Input disabled value="不可编辑" onChange={() => {}} />
    </Field>
    <Field label="Select">
      <Select defaultValue="买入">
        <option value="买入">买入</option>
        <option value="卖出">卖出</option>
      </Select>
    </Field>
    <Field label="Textarea(md)">
      <Textarea rows={2} placeholder="问问 600519.SH 的基本面/估值/资金…" />
    </Field>
    <div className="rounded-card bg-dark p-sp-3">
      <Textarea rows={2} placeholder="暗卡变体(研判副驾)" className="resize-none border-0 bg-dark-hover text-xs text-on-dark placeholder:text-on-dark-3" />
    </div>
  </div>
);
