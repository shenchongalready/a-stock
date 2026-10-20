import { AppearanceSettings } from "@/features/settings/AppearanceSettings";
import { SettingsProfiles } from "@/features/settings/SettingsProfiles";
import { SettingsSessions } from "@/features/settings/SettingsSessions";

/** 个人设置：所有认证用户可达；个人 LLM 与会话不再借用 ADMIN Ops 边界。 */
export default function SettingsPage() {
  return (
    <div className="flex flex-col gap-sp-4">
      <header>
        <p className="text-xs font-medium text-brand">PERSONAL SETTINGS</p>
        <h1 className="mt-sp-1 text-2xl font-semibold tracking-tight text-primary">个人设置</h1>
        <p className="mt-sp-1 text-sm text-secondary">管理界面外观、当前账户的 LLM Profile 与登录会话；系统数据源仍由管理员在运维页维护。</p>
      </header>
      <AppearanceSettings />
      <SettingsProfiles />
      <SettingsSessions />
    </div>
  );
}
