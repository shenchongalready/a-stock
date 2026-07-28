import { useState, type ReactNode } from "react";
import { AlertTriangle } from "lucide-react";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";

/**
 * 运维写动作二次确认按钮(触发同步/启停/推送/新建复用):
 * 点击 → 弹窗明示影响 → 确认才 onConfirm。避免误触真库写操作。
 */
export function OpsConfirmButton({
  label,
  title,
  description,
  confirmText = "确认执行",
  icon,
  variant = "secondary",
  size = "sm",
  pending,
  onConfirm,
}: {
  label: ReactNode;
  title: string;
  description: ReactNode;
  confirmText?: string;
  icon?: ReactNode;
  variant?: "primary" | "secondary";
  size?: "sm" | "md";
  pending?: boolean;
  onConfirm: () => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant={variant} size={size} disabled={pending} onClick={() => setOpen(true)}>
        {icon}
        {label}
      </Button>
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title={title}
        footer={
          <>
            <Button variant="secondary" size="sm" onClick={() => setOpen(false)}>
              取消
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={pending}
              onClick={() => {
                onConfirm();
                setOpen(false);
              }}
            >
              {pending ? "提交中…" : confirmText}
            </Button>
          </>
        }
      >
        <div className="flex items-start gap-sp-2 rounded-card bg-warn-surface p-sp-3 text-xs text-secondary">
          <AlertTriangle size={14} className="mt-0.5 shrink-0 text-warn" aria-hidden />
          <span>{description}</span>
        </div>
      </Dialog>
    </>
  );
}
