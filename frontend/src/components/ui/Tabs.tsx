import type { ReactNode } from "react";
import * as RadixTabs from "@radix-ui/react-tabs";
import { cn } from "@/lib/cn";

export interface TabItem {
  value: string;
  label: ReactNode;
  content: ReactNode;
}

/** 共享 Tab(Radix;证据 tab / 市场榜单 tab 复用)。下划线 active,横向可滚。 */
export function Tabs({ items, defaultValue, className }: { items: TabItem[]; defaultValue?: string; className?: string }) {
  return (
    <RadixTabs.Root defaultValue={defaultValue ?? items[0]?.value} className={className}>
      <RadixTabs.List className="flex gap-sp-1 overflow-x-auto border-b border-hairline">
        {items.map((t) => (
          <RadixTabs.Trigger
            key={t.value}
            value={t.value}
            className={cn(
              "-mb-px whitespace-nowrap border-b-2 border-transparent px-sp-3 py-sp-2 text-sm text-secondary transition-colors",
              "hover:text-primary data-[state=active]:border-brand data-[state=active]:font-medium data-[state=active]:text-primary",
            )}
          >
            {t.label}
          </RadixTabs.Trigger>
        ))}
      </RadixTabs.List>
      {items.map((t) => (
        <RadixTabs.Content key={t.value} value={t.value} className="pt-sp-3 focus:outline-none">
          {t.content}
        </RadixTabs.Content>
      ))}
    </RadixTabs.Root>
  );
}
