import { Tabs } from "@/components/ui/Tabs";
import { DiscoverScreener } from "@/features/discover/DiscoverScreener";
import { DiscoverThemes } from "@/features/discover/DiscoverThemes";
import { DiscoverGroups } from "@/features/discover/DiscoverGroups";
import { CandidatePool } from "@/features/pool/CandidatePool";

/**
 * 发现 `/discover`(PAGESPEC §5 `.dc 1648–1759`):dscTabs 3 tab——智能选股 / 主题赛道 / 自选分组;
 * FE-2:下半区通栏固定「候选池」区块(发现的终点容器)——三入口 + 一池子,发现页自闭环(F-3)。
 * 页面只组合 features/*。找机会入口:NL 选股 + 快速调研 + 主题/分组管理。
 */
export default function DiscoverPage() {
  return (
    <div className="flex flex-col gap-sp-3">
      {/* 批6:去大标题(设计只 tab 行) */}
      <Tabs
        items={[
          { value: "screener", label: "智能选股", content: <DiscoverScreener /> },
          { value: "themes", label: "主题赛道", content: <DiscoverThemes /> },
          { value: "groups", label: "自选分组", content: <DiscoverGroups /> },
        ]}
      />
      <CandidatePool />
    </div>
  );
}
