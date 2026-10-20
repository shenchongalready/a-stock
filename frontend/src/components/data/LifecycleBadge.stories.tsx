import { LifecycleBadge, LIFECYCLE_STAGES } from "./LifecycleBadge";

/**
 * FE-4 D-8:生命周期徽标 6 态(CANDIDATE 中性灰/VERIFYING 信息蓝/VERIFIED 青/DECIDED 品牌色/
 * HOLDING 琥珀/ARCHIVED 弱灰)。暗态靠 [data-theme="dark"] 容器触发 tokens.css 覆盖块——组件零改动。
 */

/** 亮主题 6 态一排。 */
export const LightSixStages = () => (
  <div className="flex flex-wrap items-center gap-sp-3 rounded-card border border-line bg-card p-sp-4">
    {LIFECYCLE_STAGES.map((s) => (
      <LifecycleBadge key={s} stage={s} />
    ))}
  </div>
);

/** 暗主题映射(data-theme=dark 作用域,深底演示)。 */
export const DarkSixStages = () => (
  <div data-theme="dark" className="flex flex-wrap items-center gap-sp-3 rounded-card bg-dark p-sp-4">
    {LIFECYCLE_STAGES.map((s) => (
      <LifecycleBadge key={s} stage={s} className="bg-dark-hover" />
    ))}
  </div>
);
