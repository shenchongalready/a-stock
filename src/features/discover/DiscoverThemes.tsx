import { useState } from "react";
import { Plus } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Button } from "@/components/ui/Button";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useDeleteTheme, useThemes } from "@/api/hooks/discover";
import { useAddThemeMembersToPool } from "@/api/hooks/watchlist";
import type { Theme } from "@/api/schemas/discover";
import { useAuth } from "@/app/auth";
import { ThemeEditorDialog, ThemeMembersDialog } from "./ThemeDialogs";
import { ThemeActionDialog, ThemeList, type ThemeAction } from "./DiscoverThemeSections";
import { AutoThemeCandidates } from "./AutoThemeCandidates";

/**
 * 主题赛道(PAGESPEC §5 `.dc 1710`,批6):设计单列横向行(名 + kind badge + description 副标题)。
 * FE-CONSUME-001 f(BE-013 ㉒·已合):渲成分数 `member_count` + 主题层涨跌% `avg_pct_chg`(全成员均值·量纲 percent·tone auto)。
 * FE-1:行级「成分入池」——现 UI 无成分列表 → 最简形态整题一键(GET members → batch,source=THEME、ref=theme_id)。
 */
export function DiscoverThemes() {
  const q = useThemes();
  const { status, role } = useAuth();
  const addTheme = useAddThemeMembersToPool();
  const remove = useDeleteTheme();
  const [editing, setEditing] = useState<Theme>();
  const [editorOpen, setEditorOpen] = useState(false);
  const [membersTheme, setMembersTheme] = useState<Theme>();
  const [action, setAction] = useState<ThemeAction>();
  const actionPending = addTheme.isPending || remove.isPending;
  const isAdmin = status === "authed" && role?.toLowerCase() === "admin";
  const openEdit = (theme: Theme) => { setEditing(theme); setEditorOpen(true); };

  const confirmAction = () => {
    if (!action?.theme.id) return;
    const close = { onSuccess: () => setAction(undefined) };
    if (action.kind === "delete") remove.mutate(action.theme.id, close);
    else addTheme.mutate({ themeId: action.theme.id }, close);
  };

  return (
    <Card>
      <SectionHeader
        title="主题赛道"
        meta={<SourceBadge label="主题" endpoint="/themes" />}
        action={
          <Button variant="secondary" size="sm" onClick={() => { setEditing(undefined); setEditorOpen(true); }}>
            <Plus size={14} aria-hidden /> 新建主题
          </Button>
        }
      />
      <CardBody className="py-sp-1">
        <DataBlock query={q} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无主题" />} errorMessage="主题读取失败">
          {(themes) => <ThemeList themes={themes} onMembers={setMembersTheme} onAction={setAction} onEdit={openEdit} />}
        </DataBlock>
      </CardBody>
      {isAdmin ? <AutoThemeCandidates /> : null}
      <ThemeEditorDialog theme={editing} open={editorOpen} onOpenChange={setEditorOpen} />
      <ThemeMembersDialog theme={membersTheme} open={membersTheme != null} onOpenChange={(open) => { if (!open) setMembersTheme(undefined); }} />
      <ThemeActionDialog action={action} pending={actionPending} onClose={() => setAction(undefined)} onConfirm={confirmAction} />
    </Card>
  );
}
