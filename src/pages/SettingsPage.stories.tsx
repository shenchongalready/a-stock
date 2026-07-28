import type { Story } from "@ladle/react";
import { llmProfileConfiguredFixture } from "@/api/msw/ops-fixtures";
import type { LlmProfile } from "@/api/schemas/ops";
import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { SourceBadge } from "@/components/data/SourceBadge";
import { Button } from "@/components/ui/Button";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { ProfileCard } from "@/features/settings/SettingsProfiles";

type State = "loading" | "empty" | "error" | "configured";

function QueryState({ state }: { state: State }) {
  const configured = llmProfileConfiguredFixture as LlmProfile;
  const query = state === "loading"
    ? { data: undefined, isPending: true, isError: false }
    : state === "error"
      ? { data: undefined, isPending: false, isError: true, error: new globalThis.Error("offline"), refetch: () => {} }
      : { data: state === "empty" ? [] : [configured], isPending: false, isError: false };
  return (
    <DataBlock
      query={query}
      skeletonHeight={220}
      isEmpty={(rows) => rows.length === 0}
      empty={<EmptyState kind="onboarding" title="尚无 LLM Profile" description="配置当前账户自己的模型与 API Key；密钥只提交、不回显。" action={<Button variant="primary" size="sm">配置第一个 Profile</Button>} />}
      errorMessage="Profile 读取失败"
    >
      {(rows) => <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,30rem),1fr))] gap-sp-3">{rows.map((profile) => <ProfileCard key={profile.id} profile={profile} onEdit={() => {}} onDefault={() => {}} onTest={() => {}} onDelete={() => {}} />)}</div>}
    </DataBlock>
  );
}

function VisualPage({ state }: { state: State }) {
  return (
    <div className="flex flex-col gap-sp-4 rounded-card bg-page p-sp-4">
      <header>
        <p className="text-xs font-medium text-brand">PERSONAL SETTINGS</p>
        <h1 className="mt-sp-1 text-2xl font-semibold tracking-tight text-primary">个人设置</h1>
        <p className="mt-sp-1 text-sm text-secondary">管理当前账户的 LLM Profile 与登录会话。</p>
      </header>
      <Card>
        <SectionHeader title="LLM Profile" meta={<SourceBadge label="个人 LLM 配置" endpoint="/config/llm/profiles" />} action={<Button variant="primary" size="sm">新建 Profile</Button>} />
        <CardBody><QueryState state={state} /></CardBody>
      </Card>
      <Card>
        <SectionHeader title="登录会话" meta={<SourceBadge label="当前账户会话" endpoint="/auth/sessions" />} />
        <CardBody><p className="text-xs text-secondary">MacBook Pro · 10.0.0.12 · 最近活跃 07-19 10:30</p></CardBody>
      </Card>
    </div>
  );
}

function ResponsivePair({ state }: { state: State }) {
  return (
    <div className="flex flex-col gap-sp-6">
      <section className="w-[390px] max-w-full"><p className="mb-sp-2 text-xs text-meta">390px</p><VisualPage state={state} /></section>
      <section className="w-[1280px] max-w-full"><p className="mb-sp-2 text-xs text-meta">1280px</p><VisualPage state={state} /></section>
    </div>
  );
}

export const Loading: Story = () => <ResponsivePair state="loading" />;
export const Empty: Story = () => <ResponsivePair state="empty" />;
export const Error: Story = () => <ResponsivePair state="error" />;
export const Configured: Story = () => <ResponsivePair state="configured" />;
