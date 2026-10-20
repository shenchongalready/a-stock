import { useNavigate } from "react-router-dom";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import type { ReviewRow } from "@/api/schemas/portfolio";
import { isBuy } from "@/lib/semantics";

function Field({ label, text }: { label: string; text: string }) {
  return <p className="text-xs text-secondary"><span className="text-meta">{label}:</span> {text}</p>;
}

/** 单张复盘富卡；字段、方向色与个股导航保持既有语义。 */
export function PortfolioReviewCard({ review, fallbackKey }: { review: ReviewRow; fallbackKey: number }) {
  const nav = useNavigate();
  const direction = review.side ?? review.direction;
  return (
    <button
      data-review-card={review.id != null ? String(review.id) : fallbackKey}
      type="button"
      onClick={() => review.ts_code && nav(`/s/${review.ts_code}`)}
      className="flex flex-col gap-sp-2 rounded-card border border-line bg-card p-sp-4 text-left transition-colors hover:bg-sunken"
    >
      <div className="flex items-center gap-sp-2">
        {direction ? <Badge tone={isBuy(direction) ? "bull" : "bear"}>{direction}</Badge> : null}
        <span className="truncate font-medium text-primary">{review.stock_name ?? review.ts_code ?? "—"}</span>
        {review.score != null ? <span className="text-xs text-meta">评分 {Math.round(review.score)}</span> : null}
        {review.realized_pnl != null ? <Num value={review.realized_pnl} kind="price" tone="auto" className="ml-auto text-sm" /> : null}
      </div>
      {review.mistake_tags ? (
        <div className="flex flex-wrap gap-sp-1">
          {review.mistake_tags.split(/[,,、;;]/).map((tag) => tag.trim()).filter(Boolean).map((tag, index) => (
            <Badge key={index} tone="bull">{tag}</Badge>
          ))}
        </div>
      ) : null}
      {(review.reason ?? review.rationale) ? <Field label="当初理由" text={(review.reason ?? review.rationale) as string} /> : null}
      <p className="text-xs text-secondary"><span className="text-meta">计划:</span> <span className="text-meta">交易计划结构待后端,不伪造</span></p>
      {review.lesson ? <Field label="复盘经验" text={review.lesson} /> : null}
      {review.next_action ? <Field label="下一步" text={review.next_action} /> : null}
      {review.confidence_score != null || review.emotion_score != null ? (
        <div className="flex gap-sp-3 text-[11px] text-meta">
          {review.confidence_score != null ? <span>信心 <Num value={review.confidence_score} kind="plain" className="text-secondary" /></span> : null}
          {review.emotion_score != null ? <span>情绪 <Num value={review.emotion_score} kind="plain" className="text-secondary" /></span> : null}
        </div>
      ) : null}
      {review.llm_summary ? <Field label="AI 复盘" text={review.llm_summary} /> : null}
    </button>
  );
}
