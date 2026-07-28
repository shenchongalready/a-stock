import { Monitor, Moon, Sun, type LucideIcon } from "lucide-react";
import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { cn } from "@/lib/cn";
import { useUIStore, type Theme } from "@/state/uiStore";

const OPTIONS: Array<{ value: Theme; label: string; description: string; icon: LucideIcon }> = [
  { value: "light", label: "浅色", description: "始终使用浅色外观", icon: Sun },
  { value: "dark", label: "深色", description: "始终使用深色外观", icon: Moon },
  { value: "system", label: "跟随系统", description: "随设备外观自动切换", icon: Monitor },
];

/** 本地外观偏好；native radio 保留完整键盘与读屏语义。 */
export function AppearanceSettings() {
  const theme = useUIStore((state) => state.theme);
  const setTheme = useUIStore((state) => state.setTheme);
  return (
    <Card>
      <SectionHeader title="外观" />
      <CardBody>
        <fieldset aria-label="外观主题">
          <legend className="mb-sp-3 text-xs text-meta">选择界面主题；偏好仅保存在当前浏览器。</legend>
          <div className="grid grid-cols-1 gap-sp-2 sm:grid-cols-3">
            {OPTIONS.map(({ value, label, description, icon: Icon }) => {
              const selected = theme === value;
              const descriptionId = `theme-${value}-description`;
              return (
                <label
                  key={value}
                  className={cn(
                    "flex cursor-pointer items-start gap-sp-3 rounded-btn border p-sp-3 transition-colors focus-within:ring-2 focus-within:ring-brand focus-within:ring-offset-1",
                    selected ? "border-brand bg-sunken" : "border-line bg-card hover:border-brand",
                  )}
                >
                  <input
                    className="sr-only"
                    type="radio"
                    name="theme-preference"
                    value={value}
                    checked={selected}
                    aria-label={label}
                    aria-describedby={descriptionId}
                    onChange={() => setTheme(value)}
                  />
                  <Icon className={selected ? "text-brand" : "text-secondary"} size={18} aria-hidden />
                  <span className="min-w-0">
                    <span className="block text-sm font-medium text-primary">{label}</span>
                    <span id={descriptionId} className="mt-sp-1 block text-xs text-meta">{description}</span>
                  </span>
                </label>
              );
            })}
          </div>
        </fieldset>
      </CardBody>
    </Card>
  );
}
