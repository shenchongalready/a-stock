import type { ButtonHTMLAttributes } from "react";
import { cn } from "@/lib/cn";

type Variant = "primary" | "secondary" | "ghost";
type Size = "sm" | "md";

const VARIANT: Record<Variant, string> = {
  primary: "bg-brand text-on-dark hover:bg-brand-hover active:bg-brand-hover",
  secondary: "border border-line bg-card text-primary hover:bg-sunken active:bg-sunken",
  ghost: "text-secondary hover:bg-sunken active:bg-sunken",
};
const SIZE: Record<Size, string> = {
  sm: "h-8 px-sp-3 text-xs",
  md: "h-[34px] px-sp-4 text-sm",
};

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
}

/** 按钮。compact 控件高 ~34px(TECHNICAL §2.5)。pending 时禁用去重(SPECS ③ 由调用方传 disabled)。 */
export function Button({ variant = "secondary", size = "md", className, type = "button", ...rest }: ButtonProps) {
  return (
    <button
      type={type}
      className={cn(
        "inline-flex items-center justify-center gap-sp-2 rounded-btn font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-1",
        VARIANT[variant],
        SIZE[size],
        className,
      )}
      {...rest}
    />
  );
}
