import { forwardRef, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import { cn } from "@/lib/cn";

/**
 * 表单原语(P0-2,shadcn Input/Select 派生改 semantic token;收编 2 份 inputCls + 6 处内联串)。
 * 三尺寸:sm(密表/行内)/ md(标准表单)/ lg(登录 46px·bg-card·ring)。
 * 变体走 className 覆盖(cn=twMerge 后者胜):暗卡 `border-0 bg-dark-hover`、行内 `w-auto` 等。
 */
const base =
  "w-full rounded-btn border border-line bg-page text-primary outline-none focus:border-brand disabled:cursor-not-allowed disabled:opacity-60";
const SIZE = {
  sm: "px-sp-2 py-sp-1 text-xs",
  md: "px-sp-3 py-sp-2 text-sm",
  lg: "h-[46px] bg-card px-sp-4 text-[15px] transition-shadow focus:ring-2 focus:ring-brand",
} as const;
export type InputSize = keyof typeof SIZE;

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement> & { uiSize?: InputSize }>(
  ({ uiSize = "md", className, ...props }, ref) => <input ref={ref} className={cn(base, SIZE[uiSize], className)} {...props} />,
);
Input.displayName = "Input";

export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement> & { uiSize?: InputSize }>(
  ({ uiSize = "md", className, ...props }, ref) => <select ref={ref} className={cn(base, SIZE[uiSize], className)} {...props} />,
);
Select.displayName = "Select";

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement> & { uiSize?: InputSize }>(
  ({ uiSize = "md", className, ...props }, ref) => <textarea ref={ref} className={cn(base, SIZE[uiSize], className)} {...props} />,
);
Textarea.displayName = "Textarea";

/** label + control + 错误位(收编 TradeModal/LoginPage 两份本地 Field;错误色=bull,项目错误语义)。 */
export function Field({
  label,
  error,
  children,
  className,
  labelClassName,
}: {
  label?: ReactNode;
  error?: ReactNode;
  children: ReactNode;
  className?: string;
  labelClassName?: string;
}) {
  return (
    <label className={cn("flex flex-col gap-sp-1", className)}>
      {label ? <span className={cn("text-xs text-meta", labelClassName)}>{label}</span> : null}
      {children}
      {error ? <span className="text-xs text-bull-text">{error}</span> : null}
    </label>
  );
}
