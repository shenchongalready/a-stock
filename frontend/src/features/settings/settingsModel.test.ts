import { describe, expect, it } from "vitest";
import { llmProfilesSchema, llmProfileSchema, llmProfileTestResultSchema } from "@/api/schemas/ops";
import { llmProfileConfiguredFixture, llmProviderRegistryFixture } from "@/api/msw/ops-fixtures";
import { buildProfileWrite, draftForProfile } from "./settingsModel";

describe("个人 LLM Profile 请求模型", () => {
  it("OFFICIAL 创建要求 model/key，显式 confirm 且不提交自定义 base_url", () => {
    const draft = { ...draftForProfile(undefined, llmProviderRegistryFixture), name: "官方模型" };
    const built = buildProfileWrite(draft, "temporary-secret", false);
    expect(built).toMatchObject({ ok: true, data: { provider_kind: "OFFICIAL", model: "gpt-5.4-mini", confirm: true } });
    if (built.ok) expect(built.data).not.toHaveProperty("base_url");
    expect(buildProfileWrite(draft, "", false).ok).toBe(false);
  });

  it("CUSTOM 约束 base_url；编辑 key 留空时请求中完全省略 api_key", () => {
    const custom = {
      ...draftForProfile(undefined, llmProviderRegistryFixture),
      name: "私有网关", provider_kind: "CUSTOM" as const, provider: "INTERNAL", base_url: "https://llm.example.test/v1", model: "model-a",
    };
    const create = buildProfileWrite(custom, "temporary-secret", false);
    expect(create).toMatchObject({ ok: true, data: { provider_kind: "CUSTOM", base_url: "https://llm.example.test/v1", confirm: true } });
    const update = buildProfileWrite(custom, "", true);
    expect(update.ok).toBe(true);
    if (update.ok) expect(update.data).not.toHaveProperty("api_key");
  });

  it("编辑目录外 legacy 官方模型只改普通字段时保留原 model", () => {
    const legacy = { ...llmProfileConfiguredFixture, model: "gpt-legacy-retired" };
    const draft = { ...draftForProfile(llmProfileSchema.parse(legacy), llmProviderRegistryFixture), name: "旧模型改名", timeout_seconds: 90 };
    expect(draft.model).toBe("gpt-legacy-retired");
    const update = buildProfileWrite(draft, "", true);
    expect(update).toMatchObject({ ok: true, data: { name: "旧模型改名", timeout_seconds: 90, model: "gpt-legacy-retired" } });
  });

  it.each([
    ["GET list", () => llmProfilesSchema.parse([llmProfileConfiguredFixture])[0]],
    ["POST", () => llmProfileSchema.parse(llmProfileConfiguredFixture)],
    ["PUT", () => llmProfileSchema.parse(llmProfileConfiguredFixture)],
    ["default", () => llmProfileSchema.parse(llmProfileConfiguredFixture)],
    ["test", () => llmProfileTestResultSchema.parse({ ok: true, profile: llmProfileConfiguredFixture }).profile],
  ])("%s 传输行接收过渡字段并在输出剥离", (_chain, parse) => {
    const output = parse();
    expect(output).not.toHaveProperty("secret_version");
    expect(output).not.toHaveProperty("metadata");
  });

  it("transport strict 拒绝密钥列与未知字段", () => {
    expect(llmProfileSchema.safeParse({ ...llmProfileConfiguredFixture, api_key: "unexpected-secret" }).success).toBe(false);
    expect(llmProfileSchema.safeParse({ ...llmProfileConfiguredFixture, encrypted_api_key: "ciphertext" }).success).toBe(false);
    expect(llmProfileSchema.safeParse({ ...llmProfileConfiguredFixture, unknown_internal: true }).success).toBe(false);
    expect(llmProfileSchema.safeParse({ id: 7, name: "残缺行" }).success).toBe(false);
  });
});
