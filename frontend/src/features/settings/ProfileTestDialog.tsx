import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { useTestLlmProfile } from "@/api/hooks/settings";
import type { LlmProfile } from "@/api/schemas/ops";
import { useOwnedAsyncAction } from "@/lib/useOwnedAsyncAction";

export interface TestingProfile {
  profile: LlmProfile;
  generation: number;
}
export interface TestingRequest {
  profileId: number;
  generation: number;
}

export function ProfileTestDialog({
  testing,
  testGeneration,
  test,
  setTesting,
  setTestingRequest,
}: {
  testing?: TestingProfile;
  testGeneration: MutableRefObject<number>;
  test: ReturnType<typeof useTestLlmProfile>;
  setTesting: Dispatch<SetStateAction<TestingProfile | undefined>>;
  setTestingRequest: Dispatch<SetStateAction<TestingRequest | undefined>>;
}) {
  const action = useOwnedAsyncAction({
    scope: testing ? `profile:${testing.profile.id}` : "closed",
    generation: testing?.generation ?? testGeneration.current,
  });
  const confirm = () => {
    if (!testing) return;
    const request = testing;
    const releaseRequest = () => setTestingRequest((current) =>
      current?.profileId === request.profile.id && current.generation === request.generation
        ? undefined
        : current,
    );
    const running = action.run(
      () => test.mutateAsync({
        profileId: request.profile.id,
        timeoutSeconds: request.profile.timeout_seconds,
      }),
      {
        onStart: () => setTestingRequest({
          profileId: request.profile.id,
          generation: request.generation,
        }),
        onSuccess: () => setTesting(undefined),
      },
    );
    void running.then(releaseRequest, releaseRequest);
  };
  return (
    <Dialog
      open={testing != null}
      onOpenChange={(open) => {
        if (!open) setTesting(undefined);
      }}
      title={`连通测试 · ${testing?.profile.name ?? "Profile"}`}
      description="会向所选模型发送最小测试请求并消耗少量额度。"
      footer={
        <>
          <Button size="sm" onClick={() => setTesting(undefined)}>
            取消
          </Button>
          <Button
            variant="primary"
            size="sm"
            disabled={action.pending}
            onClick={confirm}
          >
            {action.pending
              ? "测试中…"
              : "确认测试"}
          </Button>
        </>
      }
    />
  );
}
