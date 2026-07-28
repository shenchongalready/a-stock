import type { ReactNode } from "react";
import type {
  FieldErrors,
  SubmitHandler,
  UseFormHandleSubmit,
  UseFormRegister,
} from "react-hook-form";
import { z } from "zod";
import { toast } from "sonner";
import { cn } from "@/lib/cn";
import { APP_NAME } from "@/lib/constants";
import { Button } from "@/components/ui/Button";
import { Dot } from "@/components/ui/Badge";
import { Field as SharedField, Input } from "@/components/ui/Input";

export const loginSchema = z.object({
  username: z.string().min(1, "请输入邮箱或用户名"),
  password: z.string().min(1, "请输入密码"),
  remember: z.boolean().optional(),
});
export type LoginFormValues = z.infer<typeof loginSchema>;

export function LoginBrandPanel() {
  return (
    <div className="hidden flex-col justify-between bg-dark p-sp-8 text-on-dark shadow-elev-focus lg:flex">
      <div className="flex items-center gap-sp-3">
        <span className="flex h-[30px] w-[30px] items-center justify-center rounded-btn bg-brand">
          <span className="h-2.5 w-2.5 rounded-full bg-on-dark" aria-hidden />
        </span>
        <span className="text-[17px] font-semibold tracking-tight">
          {APP_NAME}
        </span>
      </div>
      <div className="max-w-md">
        <div className="mb-sp-5 inline-flex items-center gap-sp-2 rounded-card border border-live bg-dark-hover px-sp-3 py-sp-1">
          <Dot tone="live" pulse />
          <span className="text-xs text-live-bright">
            A 股全市场 · 实时在线
          </span>
        </div>
        <h1 className="text-[46px] font-bold leading-[1.08] tracking-tight">
          看过盘的，
          <br />
          不止是你。
        </h1>
        <p className="mt-sp-5 text-base leading-relaxed text-on-dark-2">
          研判、决策卡、埋伏预警、回测三重验证、行为偏差画像——一个有据可循、每条结论都挂引用的投研副驾。
        </p>
        <div className="mt-sp-8 flex gap-sp-6">
          <Stat value="5,300+" label="覆盖标的" />
          <div className="w-px bg-on-dark-3" />
          <Stat value="9 段" label="结构化研判" tone="bear" />
          <div className="w-px bg-on-dark-3" />
          <Stat value="3 重" label="回测统计验证" tone="info" />
        </div>
      </div>
      <div className="flex items-center gap-sp-2 text-[11.5px] text-on-dark-3">
        <span className="num">数据源 Tushare · mootdx</span>
        <span
          className="h-[3px] w-[3px] rounded-full bg-on-dark-3"
          aria-hidden
        />
        <span>每条 AI 结论可溯源 · 无引用不渲染</span>
      </div>
    </div>
  );
}

function LoginCredentialFields({
  register,
  errors,
  pending,
}: {
  register: UseFormRegister<LoginFormValues>;
  errors: FieldErrors<LoginFormValues>;
  pending: boolean;
}) {
  return (
    <div className="mt-[34px] flex flex-col gap-sp-3">
      <Field label="邮箱 / 用户名" error={errors.username?.message}>
        <Input
          uiSize="lg"
          type="text"
          autoComplete="username"
          {...register("username")}
        />
      </Field>
      <Field label="密码" error={errors.password?.message}>
        <Input
          uiSize="lg"
          type="password"
          autoComplete="current-password"
          {...register("password")}
        />
      </Field>
      <LoginRememberRow register={register} />
      <Button
        type="submit"
        variant="primary"
        className="mt-sp-1 h-12 text-[15px]"
        disabled={pending}
      >
        {pending ? "登录中…" : "登录"}
      </Button>
      <button
        type="button"
        disabled
        title="后端暂无演示账户端点"
        className="flex h-12 w-full cursor-not-allowed items-center justify-center gap-sp-2 rounded-btn border border-line bg-card text-[14.5px] font-medium text-meta"
      >
        <span className="h-[7px] w-[7px] rounded-full bg-line" aria-hidden />
        演示账户待后端
      </button>
    </div>
  );
}

function LoginRememberRow({
  register,
}: {
  register: UseFormRegister<LoginFormValues>;
}) {
  return (
    <div className="flex items-center justify-between">
      <label className="flex cursor-pointer items-center gap-sp-2 text-[13px] text-secondary">
        <span className="relative inline-flex h-[17px] w-[17px] items-center justify-center">
          <input
            type="checkbox"
            className="peer absolute inset-0 cursor-pointer opacity-0"
            {...register("remember")}
          />
          <span className="flex h-[17px] w-[17px] items-center justify-center rounded-[4px] border border-line bg-card transition-colors peer-checked:border-brand peer-checked:bg-brand">
            <svg
              width="11"
              height="11"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth={3}
              strokeLinecap="round"
              strokeLinejoin="round"
              className="text-on-dark"
              aria-hidden
            >
              <path d="M5 12l5 5L20 6" />
            </svg>
          </span>
        </span>
        保持登录
      </label>
      <button
        type="button"
        onClick={() => toast("密码重置暂无自助入口,请联系管理员重置。")}
        className="text-[13px] font-medium text-brand transition-opacity hover:opacity-75"
      >
        忘记密码?
      </button>
    </div>
  );
}

export function LoginFormPanel({
  register,
  errors,
  pending,
  handleSubmit,
  onSubmit,
}: {
  register: UseFormRegister<LoginFormValues>;
  errors: FieldErrors<LoginFormValues>;
  pending: boolean;
  handleSubmit: UseFormHandleSubmit<LoginFormValues>;
  onSubmit: SubmitHandler<LoginFormValues>;
}) {
  return (
    <div className="flex flex-col items-center justify-center p-sp-8">
      <form
        onSubmit={handleSubmit(onSubmit)}
        className="w-full max-w-[340px]"
        noValidate
      >
        <h2 className="text-3xl font-[660] tracking-tight text-primary">
          欢迎回来
        </h2>
        <p className="mt-sp-2 text-[15px] text-meta">登录你的投研工作台</p>
        <LoginCredentialFields
          register={register}
          errors={errors}
          pending={pending}
        />
        <p className="mt-sp-6 border-t border-hairline pt-sp-5 text-center text-[13px] text-meta">
          还没有账户?
          <button
            type="button"
            onClick={() => toast("邀请制注册,请联系管理员获取邀请码。")}
            className="ml-sp-1 font-medium text-brand transition-opacity hover:opacity-75"
          >
            申请邀请码
          </button>
        </p>
      </form>
    </div>
  );
}

function Stat({
  value,
  label,
  tone,
}: {
  value: string;
  label: string;
  tone?: "bear" | "info";
}) {
  const color =
    tone === "bear"
      ? "text-bear"
      : tone === "info"
        ? "text-info"
        : "text-on-dark";
  return (
    <div>
      <div className={cn("num text-2xl font-semibold", color)}>{value}</div>
      <div className="mt-sp-1 text-xs text-on-dark-3">{label}</div>
    </div>
  );
}

function Field({
  label,
  error,
  children,
}: {
  label: string;
  error?: string;
  children: ReactNode;
}) {
  return (
    <SharedField
      label={label}
      error={error}
      className="gap-sp-2"
      labelClassName="text-[12.5px] font-medium text-secondary"
    >
      {children}
    </SharedField>
  );
}
