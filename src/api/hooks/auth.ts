import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, ApiError } from "../client";
import {
  authIntentFromError,
  claimAuthIntentSettlement,
  destroyLoginSecret,
  enqueueAuthIntent,
  finishAuthIntent,
  publishAuthEpoch,
  readLoginSecret,
  recoverFailedAuthIntent,
  runAsAuthOwner,
  type AuthIntentResult,
  type AuthOperationToken,
  type AuthReconcileRequest,
  type LoginSubmission,
} from "../authCoordinator";
import { parseStrict } from "../schemas/common";
import { authUserSchema, loginResultSchema, type AuthUser } from "../schemas/auth";

export const AUTH_ME_KEY = ["auth", "me"] as const;

export async function fetchAuthMe(signal?: AbortSignal, suppressUnauthorized = false): Promise<AuthUser> {
  const data = await api.get<unknown>("/auth/me", undefined, { signal, suppressUnauthorized });
  return parseStrict(authUserSchema, data);
}

/** GET /auth/me(登录态:200=用户 / 401=guest)。401 不重试,由 client 派事件 + query error → guest。 */
export function useAuthMe(enabled = true) {
  return useQuery({
    queryKey: AUTH_ME_KEY,
    queryFn: ({ signal }) => fetchAuthMe(signal),
    staleTime: 60_000,
    retry: false,
    enabled,
  });
}

function fallbackReconcile(qc: ReturnType<typeof useQueryClient>) {
  return async (owner: AuthOperationToken, request: AuthReconcileRequest) => {
    if (request.clearImmediately) {
      runAsAuthOwner(owner, () => {
        qc.clear();
        qc.setQueryData(AUTH_ME_KEY, null);
      });
    }
    if (!request.fetch) return;
    try {
      const user = await fetchAuthMe(undefined, true);
      runAsAuthOwner(owner, () => {
        qc.clear();
        qc.setQueryData(AUTH_ME_KEY, user);
      });
    } catch {
      runAsAuthOwner(owner, () => {
        qc.clear();
        qc.setQueryData(AUTH_ME_KEY, null);
      });
    }
  };
}

/** POST /auth/login：Mutation variables 只含 opaque secretId，原始密码不进 Query cache。 */
export function useLogin() {
  const qc = useQueryClient();
  const reconcileFallback = fallbackReconcile(qc);
  return useMutation({
    mutationFn: (submission: LoginSubmission) =>
      enqueueAuthIntent("login", submission.secretId, async () => {
        const password = readLoginSecret(submission.secretId);
        try {
          const data = await api.post<unknown>("/auth/login", {
            username_or_email: submission.username_or_email,
            password,
          });
          return parseStrict(loginResultSchema, data);
        } finally {
          destroyLoginSecret(submission.secretId);
        }
      }, Boolean(qc.getQueryData<AuthUser | null>(AUTH_ME_KEY))),
    onMutate: () => {
      void qc.cancelQueries();
    },
    onSuccess: (result: AuthIntentResult<{ user: AuthUser }>) => {
      if (!claimAuthIntentSettlement(result.intentId, result.owner)) return;
      if (!runAsAuthOwner(result.owner, () => {
        qc.clear();
        qc.setQueryData(AUTH_ME_KEY, result.value.user);
        publishAuthEpoch(result.owner);
        toast.success("登录成功");
      })) return;
      finishAuthIntent(result.owner);
    },
    onError: async (error, submission) => {
      destroyLoginSecret(submission.secretId);
      const intent = authIntentFromError(error);
      if (!intent || !claimAuthIntentSettlement(intent.intentId, intent.owner)) return;
      const credentialRejected = intent.cause instanceof ApiError && (intent.cause.status === 401 || intent.cause.status === 403);
      if (!await recoverFailedAuthIntent(intent.owner, reconcileFallback, !credentialRejected)) return;
      if (!runAsAuthOwner(intent.owner, () => {
        publishAuthEpoch(intent.owner);
        toast.error(credentialRejected
          ? "登录失败:用户名或密码错误"
          : intent.cause instanceof Error ? intent.cause.message : "登录失败，请重试");
      })) return;
      finishAuthIntent(intent.owner);
    },
    onSettled: (_data, _error, submission) => destroyLoginSecret(submission.secretId),
  });
}

/** POST /auth/logout：与 login 共用 Cookie 写串行队列，旧 intent 不得覆盖新会话。 */
export function useLogout() {
  const qc = useQueryClient();
  const reconcileFallback = fallbackReconcile(qc);
  return useMutation({
    mutationFn: () => enqueueAuthIntent("logout", "current-session", () => api.post<unknown>("/auth/logout")),
    onMutate: () => {
      void qc.cancelQueries();
    },
    onSuccess: (result) => {
      if (!claimAuthIntentSettlement(result.intentId, result.owner)) return;
      if (!runAsAuthOwner(result.owner, () => {
        qc.clear();
        qc.setQueryData(AUTH_ME_KEY, null);
        publishAuthEpoch(result.owner);
      })) return;
      finishAuthIntent(result.owner);
    },
    onError: async (error) => {
      const intent = authIntentFromError(error);
      if (!intent || !claimAuthIntentSettlement(intent.intentId, intent.owner)) return;
      if (!await recoverFailedAuthIntent(intent.owner, reconcileFallback, true)) return;
      runAsAuthOwner(intent.owner, () => publishAuthEpoch(intent.owner));
      finishAuthIntent(intent.owner);
    },
  });
}
