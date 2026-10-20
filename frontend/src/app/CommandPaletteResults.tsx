import { Command } from "cmdk";
import { Archive, LineChart } from "lucide-react";
import { navigationForRole } from "./nav";
import { ARCHIVE_ENTRIES } from "./iaBoundary";

const GROUP_CLASS =
  "[&_[cmdk-group-heading]]:px-sp-2 [&_[cmdk-group-heading]]:py-sp-1 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:text-meta";
const ITEM_CLASS =
  "flex cursor-pointer items-center gap-sp-3 rounded-btn px-sp-2 py-sp-2 text-sm text-primary data-[selected=true]:bg-sunken";

export function CommandPaletteResults({
  query,
  code,
  role,
  go,
}: {
  query: string;
  code: string | null;
  role: string | null;
  go: (path: string) => void;
}) {
  return (
    <Command.List className="max-h-80 overflow-y-auto p-sp-2">
      <Command.Empty className="px-sp-3 py-sp-4 text-center text-sm text-meta">
        无匹配项
      </Command.Empty>
      {code ? (
        <Command.Group heading="个股 · 验证工位" className={GROUP_CLASS}>
          <Command.Item
            value={query}
            onSelect={() => go(`/s/${code}`)}
            className={ITEM_CLASS}
          >
            <LineChart size={16} className="text-secondary" aria-hidden />
            <span className="font-medium">
              打开个股 <span className="num">{code}</span>
            </span>
            <span className="ml-auto truncate text-xs text-meta">
              行情 · 九段研判
            </span>
          </Command.Item>
        </Command.Group>
      ) : null}
      <Command.Group heading="页面" className={GROUP_CLASS}>
        {navigationForRole(role).map((item) => {
          const Icon = item.icon;
          return (
            <Command.Item
              key={item.id}
              value={`${item.label} ${item.id} ${item.path}`}
              onSelect={() => go(item.path)}
              className={ITEM_CLASS}
            >
              <Icon size={16} className="text-secondary" aria-hidden />
              <span className="font-medium">{item.label}</span>
              <span className="ml-auto truncate text-xs text-meta">
                {item.desc}
              </span>
            </Command.Item>
          );
        })}
      </Command.Group>
      <Command.Group heading="研究中心 · 档案库" className={GROUP_CLASS}>
        {ARCHIVE_ENTRIES.map((entry) => (
          <Command.Item
            key={entry.id}
            value={`${entry.label} ${entry.keywords} ${entry.path}`}
            onSelect={() => go(entry.path)}
            className={ITEM_CLASS}
          >
            <Archive size={16} className="text-secondary" aria-hidden />
            <span className="font-medium">{entry.label}</span>
            <span className="ml-auto truncate text-xs text-meta">
              {entry.desc}
            </span>
          </Command.Item>
        ))}
      </Command.Group>
    </Command.List>
  );
}
