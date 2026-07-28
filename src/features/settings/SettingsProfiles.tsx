import { useRef, useState } from "react";
import { Check, Pencil, Plus, Trash2, Zap } from "lucide-react";
import { useLlmProfiles, useLlmProviders, useSetDefaultLlmProfile, useTestLlmProfile } from "@/api/hooks/settings";
import type { LlmProfile } from "@/api/schemas/ops";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { DataBlock, EmptyState, PartialBanner } from "@/components/ui/DataBlock";
import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { SourceBadge } from "@/components/data/SourceBadge";
import { formatMinuteTime } from "@/lib/format";
import { ProfileDeleteDialog } from "./ProfileDeleteDialog";
import { ProfileEditorDialog } from "./ProfileEditorDialog";
import { ProfileTestDialog, type TestingProfile, type TestingRequest } from "./ProfileTestDialog";

export function ProfileCard({
  profile,
  busy,
  editDisabled,
  onEdit,
  onDefault,
  onTest,
  onDelete,
}: {
  profile: LlmProfile;
  busy?: boolean;
  editDisabled?: boolean;
  onEdit: () => void;
  onDefault: () => void;
  onTest: () => void;
  onDelete: () => void;
}) {
  return (
    <article className="flex min-w-0 flex-col gap-sp-3 rounded-card border border-line bg-card p-sp-4">
      <div className="flex items-start justify-between gap-sp-3">
        <div className="min-w-0">
          <h3 className="truncate text-sm font-semibold text-primary">{profile.name}</h3>
          <p className="mt-sp-1 truncate text-xs text-meta">{profile.provider} · {profile.model}</p>
        </div>
        <span className="flex shrink-0 gap-sp-1">
          {profile.is_default ? <Badge tone="brand">默认</Badge> : null}
          <Badge tone={profile.enabled ? "live" : "neutral"}>{profile.enabled ? "启用" : "停用"}</Badge>
        </span>
      </div>
      <dl className="grid grid-cols-2 gap-sp-2 rounded-btn bg-sunken p-sp-3 text-xs">
        <div><dt className="text-meta">类型</dt><dd className="mt-0.5 text-secondary">{profile.provider_kind}</dd></div>
        <div><dt className="text-meta">API Key</dt><dd className="num mt-0.5 text-secondary">{profile.has_api_key ? profile.api_key_mask ?? "已配置" : "未配置"}</dd></div>
        <div><dt className="text-meta">超时 / 重试</dt><dd className="num mt-0.5 text-secondary">{profile.timeout_seconds}s / {profile.max_retries}</dd></div>
        <div><dt className="text-meta">连通测试</dt><dd className="mt-0.5 text-secondary">{profile.test_status ?? "未测试"}{profile.tested_at ? ` · ${formatMinuteTime(profile.tested_at)}` : ""}</dd></div>
      </dl>
      <div className="flex flex-wrap gap-sp-1">
        <Button size="sm" disabled={busy || editDisabled} onClick={onEdit}><Pencil size={13} aria-hidden />编辑</Button>
        <Button size="sm" disabled={busy || profile.is_default} onClick={onDefault}><Check size={13} aria-hidden />设默认</Button>
        <Button size="sm" disabled={busy} onClick={onTest}><Zap size={13} aria-hidden />测试</Button>
        <Button size="sm" disabled={busy} onClick={onDelete}><Trash2 size={13} aria-hidden />删除</Button>
      </div>
    </article>
  );
}

export function SettingsProfiles() {
  const providers = useLlmProviders();
  const profiles = useLlmProfiles();
  const setDefault = useSetDefaultLlmProfile();
  const test = useTestLlmProfile();
  const [editorOpen, setEditorOpen] = useState(false);
  const [editorGeneration, setEditorGeneration] = useState(0);
  const [editing, setEditing] = useState<LlmProfile>();
  const [deleting, setDeleting] = useState<LlmProfile>();
  const testGeneration = useRef(0);
  const [testing, setTesting] = useState<TestingProfile>();
  const [testingRequest, setTestingRequest] = useState<TestingRequest>();
  const registry = providers.data ?? {};
  const providerReady = providers.isSuccess && Object.keys(registry).length > 0;
  const openEditor = (profile?: LlmProfile) => {
    setEditing(profile);
    setEditorGeneration((value) => value + 1);
    setEditorOpen(true);
  };
  const openTest = (profile: LlmProfile) => {
    const generation = ++testGeneration.current;
    setTesting({ profile, generation });
    setTestingRequest(undefined);
  };
  const openCreate = () => openEditor();

  const createAction = (
    <Button variant="primary" size="sm" disabled={!providerReady} onClick={openCreate}>
      <Plus size={13} aria-hidden />新建 Profile
    </Button>
  );
  const emptyAction = (
    <Button variant="primary" size="sm" disabled={!providerReady} onClick={openCreate}>
      <Plus size={13} aria-hidden />配置第一个 Profile
    </Button>
  );

  return (
    <Card>
      <SectionHeader title="LLM Profile" meta={<SourceBadge label="个人 LLM 配置" endpoint="/config/llm/profiles" />} action={createAction} />
      <CardBody>
        {providers.isPending ? <PartialBanner note="Provider 目录加载中 · 已有 Profile 仍可查看，暂不可新建或编辑" /> : null}
        {providers.isError ? <PartialBanner note="部分可用 · Provider 目录读取失败，暂不可新建或编辑" /> : null}
        {providers.isSuccess && !providerReady ? <PartialBanner note="部分可用 · Provider 目录为空，暂不可新建或编辑" /> : null}
        <DataBlock
          query={profiles}
          skeletonHeight={250}
          isEmpty={(rows) => rows.length === 0}
          empty={<EmptyState kind="onboarding" title="尚无 LLM Profile" description="配置当前账户自己的模型与 API Key；密钥只提交、不回显。" action={emptyAction} />}
          errorMessage="Profile 读取失败"
        >
          {(rows) => (
            <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,30rem),1fr))] gap-sp-3">
              {rows.map((profile) => (
                <ProfileCard
                  key={profile.id}
                  profile={profile}
                  busy={setDefault.isPending || testingRequest?.profileId === profile.id}
                  editDisabled={!providerReady}
                  onEdit={() => openEditor(profile)}
                  onDefault={() => setDefault.mutate(profile.id)}
                  onTest={() => openTest(profile)}
                  onDelete={() => setDeleting(profile)}
                />
              ))}
            </div>
          )}
        </DataBlock>
      </CardBody>
      <ProfileEditorDialog profile={editing} registry={registry} open={editorOpen} generation={editorGeneration} onOpenChange={setEditorOpen} />
      <ProfileDeleteDialog profile={deleting} open={deleting != null} onOpenChange={(open) => { if (!open) setDeleting(undefined); }} />
      <ProfileTestDialog testing={testing} testGeneration={testGeneration} test={test} setTesting={setTesting} setTestingRequest={setTestingRequest} />
    </Card>
  );
}
