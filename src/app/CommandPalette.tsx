import { useEffect, useState } from "react";
import { Command } from "cmdk";
import * as RadixDialog from "@radix-ui/react-dialog";
import { useNavigate } from "react-router-dom";
import { useUIStore } from "@/state/uiStore";
import { useAuth } from "./auth";
import { inferTsCode } from "./iaBoundary";
import { CommandPaletteResults } from "./CommandPaletteResults";

/**
 * ⌘K / Ctrl-K 命令面板(cmdk)。落点守 FE-6 IA 边界:
 * 看票(输代码)→ 个股验证工位 `/s/:code`;看档案/复盘 → 研究中心锚点;页面跳转沿用 ALL_NAV。
 * 名称搜索待接存量搜索端点后补(FE-6 段1 不碰新端点)。
 */
export function CommandPalette() {
  const open = useUIStore((s) => s.commandOpen);
  const setOpen = useUIStore((s) => s.setCommandOpen);
  const toggle = useUIStore((s) => s.toggleCommand);
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const { role } = useAuth();
  const code = inferTsCode(q);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        toggle();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [toggle]);

  const go = (path: string) => {
    setOpen(false);
    setQ("");
    navigate(path);
  };

  return (
    <Command.Dialog
      open={open}
      onOpenChange={setOpen}
      label="命令面板"
      overlayClassName="fixed inset-0 z-50 bg-scrim backdrop-blur-sm"
      contentClassName="fixed left-1/2 top-[18%] z-50 w-full max-w-lg -translate-x-1/2 overflow-hidden rounded-card border border-line bg-card shadow-elev-2"
    >
      <RadixDialog.Title className="sr-only">命令面板</RadixDialog.Title>
      <RadixDialog.Description className="sr-only">
        输入页面名称或股票代码以跳转
      </RadixDialog.Description>
      <Command.Input
        value={q}
        onValueChange={setQ}
        placeholder="跳转页面 / 输代码开个股 / 搜档案…"
        className="w-full border-b border-hairline bg-transparent px-sp-4 py-sp-3 text-sm text-primary outline-none placeholder:text-meta"
      />
      <CommandPaletteResults query={q} code={code} role={role} go={go} />
    </Command.Dialog>
  );
}
