import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";

/**
 * FE-F102:写动作二次确认按钮(账务写口统一)——首点进入「确认」态(3s 未确认自动回弹),
 * 再点才真提交;防误触单击直写账本。
 */
export function ConfirmSubmitButton({
  label,
  confirmLabel = "再点一次确认",
  pending,
  pendingLabel = "提交中…",
  disabled,
  onConfirm,
}: {
  label: string;
  confirmLabel?: string;
  pending?: boolean;
  pendingLabel?: string;
  disabled?: boolean;
  onConfirm: () => void;
}) {
  const [arming, setArming] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  const click = () => {
    if (pending) return;
    if (!arming) {
      setArming(true);
      timer.current = setTimeout(() => setArming(false), 3000);
      return;
    }
    if (timer.current) clearTimeout(timer.current);
    setArming(false);
    onConfirm();
  };
  return (
    <Button variant="primary" size="sm" disabled={disabled || pending} onClick={click}>
      {pending ? pendingLabel : arming ? confirmLabel : label}
    </Button>
  );
}
