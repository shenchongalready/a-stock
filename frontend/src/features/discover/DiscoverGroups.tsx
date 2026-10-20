import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useWatchlistGroups } from "@/api/hooks/discover";
import { useWatchlist } from "@/api/hooks/watchlist";
import { Button } from "@/components/ui/Button";
import type { WatchlistGroup } from "@/api/schemas/discover";
import { DeleteGroupDialog, GroupEditorDialog } from "./GroupDialogs";

/**
 * 自选分组(PAGESPEC §5 `.dc 1737`,批6):卡 name + kind;**盈亏/desc 后端无 → 不显、不伪造**。
 * 数量从 watchlist `group_id` 前端聚合(真);去多余「新建分组」按钮(设计无);真库空 → EmptyState。
 */
export function DiscoverGroups() {
  const q = useWatchlistGroups();
  const wl = useWatchlist();
  const [editing, setEditing] = useState<WatchlistGroup>();
  const [editorOpen, setEditorOpen] = useState(false);
  const [deleting, setDeleting] = useState<WatchlistGroup>();
  const countByGroup = (id: string | number) => (wl.data ?? []).filter((w) => String((w as { group_id?: unknown }).group_id ?? "") === String(id)).length;
  return (
    <Card>
      <SectionHeader
        title="自选分组"
        meta={<SourceBadge label="分组" endpoint="/watchlist-groups" />}
        action={<Button size="sm" onClick={() => { setEditing(undefined); setEditorOpen(true); }}><Plus size={13} aria-hidden /> 新建分组</Button>}
      />
      <CardBody>
        <DataBlock query={q} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无分组" description="把自选股按主题/策略分组管理" />} errorMessage="分组读取失败">
          {(groups) => (
            <div className="grid grid-cols-1 gap-sp-3 sm:grid-cols-2">
              {groups.map((g) => (
                <div key={String(g.id)} className="flex items-center gap-sp-2 rounded-card border border-line bg-card p-sp-4">
                  <span className="truncate font-medium text-primary">{g.name ?? "—"}</span>
                  {g.kind ? <Badge tone="neutral">{g.kind}</Badge> : null}
                  {/* 数量前端从 watchlist group_id 聚合(真);盈亏/desc 后端无 → 不显 */}
                  <span className="ml-auto text-xs text-meta">
                    <Num value={countByGroup(g.id)} kind="int" className="text-secondary" /> 只
                  </span>
                  <Button size="sm" aria-label={`编辑 ${g.name ?? "分组"}`} onClick={() => { setEditing(g); setEditorOpen(true); }}><Pencil size={13} aria-hidden /></Button>
                  <Button size="sm" aria-label={`删除 ${g.name ?? "分组"}`} onClick={() => setDeleting(g)}><Trash2 size={13} aria-hidden /></Button>
                </div>
              ))}
            </div>
          )}
        </DataBlock>
      </CardBody>
      <GroupEditorDialog group={editing} open={editorOpen} onOpenChange={setEditorOpen} />
      <DeleteGroupDialog group={deleting} open={deleting != null} onOpenChange={(open) => { if (!open) setDeleting(undefined); }} />
    </Card>
  );
}
import { useState } from "react";
import { Pencil, Plus, Trash2 } from "lucide-react";
