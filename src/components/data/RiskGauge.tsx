/**
 * 环形仪表(0–100 / 100)。风险方向语义歧义 → 用 brand 中性色描弧,不套红涨绿跌(等级由外部 badge 表达)。
 * P2-A:Codex 核 confidence_score 真值 0-100 → 固定 0-100 clamp、去 ≤1 启发式(更稳)。
 */
export function RiskGauge({ score, size = 96 }: { score: number | null | undefined; size?: number }) {
  const pct = score == null ? null : Math.max(0, Math.min(100, score));
  const stroke = 8;
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const off = pct == null ? c : c * (1 - pct / 100);
  return (
    <div className="relative shrink-0" style={{ width: size, height: size }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="-rotate-90">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={stroke} className="stroke-sunken" />
        {pct != null ? (
          <circle
            cx={size / 2}
            cy={size / 2}
            r={r}
            fill="none"
            strokeWidth={stroke}
            strokeLinecap="round"
            strokeDasharray={c}
            strokeDashoffset={off}
            className="stroke-brand"
          />
        ) : null}
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="num text-2xl font-bold text-primary">{pct == null ? "—" : Math.round(pct)}</span>
        <span className="text-[10px] text-meta">/ 100</span>
      </div>
    </div>
  );
}
