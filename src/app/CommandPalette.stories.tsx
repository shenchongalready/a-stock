import { useEffect } from "react";
import { MemoryRouter } from "react-router-dom";
import { CommandPalette } from "./CommandPalette";
import { useUIStore } from "@/state/uiStore";

/**
 * FE-6:⌘K 落点边界(看票→个股验证工位、看档案/复盘→研究中心锚点)。
 * story 强制打开面板;导航用 MemoryRouter 隔离(选中项不真跳)。
 */
function OpenPalette() {
  useEffect(() => {
    useUIStore.setState({ commandOpen: true });
    return () => useUIStore.setState({ commandOpen: false });
  }, []);
  return (
    <MemoryRouter>
      <CommandPalette />
      <p className="text-xs text-meta">⌘K 已强制打开:「页面」+「研究中心 · 档案库」两组;输 6 位代码出「个股 · 验证工位」组。</p>
    </MemoryRouter>
  );
}

// 不设 storyName:Ladle 用它生成 story id 与虚拟模块标识符——⌘ 等符号字符崩 ladle build、中文进 id/快照文件名(FE-4 解阻修);id 回落导出名。
export const Boundary = () => <OpenPalette />;
