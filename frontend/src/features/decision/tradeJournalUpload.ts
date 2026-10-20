import { MAX_TRADE_JOURNAL_FILE_BYTES } from "@/api/schemas/decision";

export { MAX_TRADE_JOURNAL_FILE_BYTES };
export const TRADE_JOURNAL_FILE_TOO_LARGE = "文件过大(上限 20MB)";

/** 与后端 20MiB 上限对齐；选文件即拦，避免无效上传。 */
export function validateTradeJournalFile(file: File): string | null {
  return file.size > MAX_TRADE_JOURNAL_FILE_BYTES ? TRADE_JOURNAL_FILE_TOO_LARGE : null;
}

/** 仅供 Shadow Base64 JSON 契约使用；Decision Bias 禁止调用。 */
export function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error ?? new Error("读取文件失败"));
    reader.onload = () => {
      const result = reader.result;
      if (typeof result !== "string" || !result.includes(",")) {
        reject(new Error("读取文件失败"));
        return;
      }
      resolve(result.slice(result.indexOf(",") + 1));
    };
    reader.readAsDataURL(file);
  });
}
