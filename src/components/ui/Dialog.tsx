import type { ReactNode } from "react";
import * as RadixDialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { cn } from "@/lib/cn";

/** 共享弹窗(Radix Dialog):scrim 遮罩 + 居中卡片 + 标题/描述/关闭 + footer。决策确认等复用。 */
export function Dialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  className,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  className?: string;
}) {
  return (
    <RadixDialog.Root open={open} onOpenChange={onOpenChange}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="fixed inset-0 z-50 bg-scrim backdrop-blur-sm" />
        <RadixDialog.Content
          className={cn(
            "fixed left-1/2 top-1/2 z-50 max-h-[90vh] w-[92vw] max-w-md -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-card border border-line bg-card p-sp-5 shadow-elev-2 focus:outline-none",
            className,
          )}
        >
          <div className="flex items-start justify-between gap-sp-4">
            <div className="min-w-0">
              <RadixDialog.Title className="text-base font-semibold text-primary">{title}</RadixDialog.Title>
              <RadixDialog.Description className={description ? "mt-sp-1 text-xs text-meta" : "sr-only"}>
                {description ?? "对话框操作"}
              </RadixDialog.Description>
            </div>
            <RadixDialog.Close
              className="shrink-0 rounded-btn p-sp-1 text-meta transition-colors hover:bg-sunken hover:text-primary"
              aria-label="关闭"
            >
              <X size={16} aria-hidden />
            </RadixDialog.Close>
          </div>
          <div className="mt-sp-4">{children}</div>
          {footer ? <div className="mt-sp-5 flex justify-end gap-sp-2">{footer}</div> : null}
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}
