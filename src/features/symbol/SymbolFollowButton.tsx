import { useState } from "react";
import { AlertTriangle, Star } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { useSymbolFollow } from "@/api/hooks/symbolFollow";

export interface SymbolFollowButtonViewProps {
  isFollowed: boolean;
  isLoading?: boolean;
  isUnavailable?: boolean;
  isPending?: boolean;
  onFollow: () => void | Promise<void>;
  onUnfollow: () => void | Promise<void>;
}

/** 关注动作视图：取消关注属于删除，必须经共享 Dialog 二次确认。 */
export function SymbolFollowButtonView({
  isFollowed,
  isLoading = false,
  isUnavailable = false,
  isPending = false,
  onFollow,
  onUnfollow,
}: SymbolFollowButtonViewProps) {
  const [confirmOpen, setConfirmOpen] = useState(false);
  const disabled = isLoading || isUnavailable || isPending;
  const label = isLoading ? "关注状态…" : isUnavailable ? "关注不可用" : isPending ? (isFollowed ? "取消中…" : "关注中…") : isFollowed ? "已关注" : "关注";

  return (
    <>
      <Button
        variant="secondary"
        size="sm"
        disabled={disabled}
        onClick={() => {
          if (isFollowed) setConfirmOpen(true);
          else void Promise.resolve(onFollow()).catch(() => undefined);
        }}
      >
        <Star size={14} fill={isFollowed ? "currentColor" : "none"} aria-hidden /> {label}
      </Button>
      <Dialog
        open={confirmOpen}
        onOpenChange={setConfirmOpen}
        title="取消关注?"
        description="这是移出操作,不是归档。"
        footer={
          <>
            <Button variant="secondary" size="sm" disabled={isPending} onClick={() => setConfirmOpen(false)}>
              保留关注
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={isPending}
              onClick={() => {
                void Promise.resolve(onUnfollow())
                  .then(() => setConfirmOpen(false))
                  .catch(() => undefined);
              }}
            >
              {isPending ? "取消中…" : "确认取消"}
            </Button>
          </>
        }
      >
        <div className="flex items-start gap-sp-2 rounded-card bg-warn-surface p-sp-3 text-xs text-secondary">
          <AlertTriangle size={14} className="mt-0.5 shrink-0 text-warn" aria-hidden />
          <span>确认后将同时移出自选盯盘与当前生命周期；后续如需恢复，须重新关注。</span>
        </div>
      </Dialog>
    </>
  );
}

export function SymbolFollowButton({ tsCode, stockName }: { tsCode: string; stockName?: string | null }) {
  const follow = useSymbolFollow(tsCode, stockName);
  return (
    <SymbolFollowButtonView
      isFollowed={follow.isFollowed}
      isLoading={follow.isLoading}
      isUnavailable={follow.isUnavailable}
      isPending={follow.isPending}
      onFollow={follow.follow}
      onUnfollow={follow.unfollow}
    />
  );
}
