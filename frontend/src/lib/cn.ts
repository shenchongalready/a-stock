import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

/**
 * className 合并单一真相:clsx 处理条件类 + tailwind-merge 消除冲突类。
 * 全站组件统一用 cn(...),禁手拼模板字符串拼 class。
 */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
