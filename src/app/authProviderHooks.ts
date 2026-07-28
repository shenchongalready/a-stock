import { useCallback, useEffect, useRef, useSyncExternalStore } from "react";
import type { QueryClient } from "@tanstack/react-query";
import { UNAUTHORIZED_EVENT } from "@/api/client";
import {
  beginAuthOperation,
  finishAuthOperation,
  isCurrentAuthGeneration,
  isCurrentAuthOperation,
  publishAuthEpoch,
  registerAuthEpochPublisher,
  registerAuthReconcileRunner,
  requestAuthReconciliation,
  runAsAuthOwner,
  subscribeAuthRuntime,
  type AuthOperationToken,
  type AuthReconcileRequest,
  type UnauthorizedEventDetail,
} from "@/api/authCoordinator";
import { disposeAuthCookieLock } from "@/api/authCookieLock";
import { AUTH_ME_KEY, fetchAuthMe } from "@/api/hooks/auth";
import type { AuthUser } from "@/api/schemas/auth";
import { createAuthEpochBridge } from "./authEpoch";
import { isAbortError } from "@/lib/publicError";

interface ActiveReconciliation {
  owner: AuthOperationToken;
  controller: AbortController;
}
const samePrincipal = (left: AuthUser | null | undefined, right: AuthUser) =>
  left?.id === right.id &&
  (left.role ?? "").toLowerCase() === (right.role ?? "").toLowerCase();
export function useAuthCachedUser(queryClient: QueryClient) {
  const subscribe = useCallback(
    (notify: () => void) => queryClient.getQueryCache().subscribe(notify),
    [queryClient],
  );
  const snapshot = useCallback(
    () => queryClient.getQueryData<AuthUser | null | undefined>(AUTH_ME_KEY),
    [queryClient],
  );
  return useSyncExternalStore(subscribe, snapshot, () => undefined);
}

export function useAuthReconciliation(queryClient: QueryClient) {
  const active = useRef<ActiveReconciliation | null>(null);
  const run = useCallback(
    async (owner: AuthOperationToken, request: AuthReconcileRequest) => {
      if (!isCurrentAuthOperation(owner)) return;
      if (request.clearImmediately) {
        runAsAuthOwner(owner, () => {
          void queryClient.cancelQueries();
          queryClient.clear();
          queryClient.setQueryData(AUTH_ME_KEY, null);
        });
      }
      if (!request.fetch || !isCurrentAuthOperation(owner)) return;
      active.current?.controller.abort();
      const previousUser = queryClient.getQueryData<AuthUser | null>(
        AUTH_ME_KEY,
      );
      const controller = new AbortController();
      active.current = { owner, controller };
      void queryClient.cancelQueries();
      try {
        const nextUser = await fetchAuthMe(controller.signal, true);
        runAsAuthOwner(owner, () => {
          if (
            !request.clearImmediately &&
            !samePrincipal(previousUser, nextUser)
          )
            queryClient.clear();
          queryClient.setQueryData(AUTH_ME_KEY, nextUser);
        });
      } catch (error) {
        if (!isAbortError(error))
          runAsAuthOwner(owner, () => {
            queryClient.clear();
            queryClient.setQueryData(AUTH_ME_KEY, null);
          });
      } finally {
        if (active.current?.owner.id === owner.id) active.current = null;
      }
    },
    [queryClient],
  );

  useEffect(
    () =>
      subscribeAuthRuntime(() => {
        const request = active.current;
        if (request && !isCurrentAuthOperation(request.owner))
          request.controller.abort();
      }),
    [],
  );

  useEffect(() => {
    const unregisterReconciler = registerAuthReconcileRunner(run);
    const bridge = createAuthEpochBridge((epoch) => {
      void requestAuthReconciliation(`epoch:${epoch}`, true);
    });
    const unregisterPublisher = registerAuthEpochPublisher((epoch) =>
      bridge.publish(epoch),
    );
    const onFocus = () => {
      void requestAuthReconciliation("focus", false);
    };
    window.addEventListener("focus", onFocus);
    return () => {
      active.current?.controller.abort();
      unregisterReconciler();
      unregisterPublisher();
      bridge.dispose();
      disposeAuthCookieLock();
      window.removeEventListener("focus", onFocus);
    };
  }, [run]);
}

export function useUnauthorizedAuthReset(queryClient: QueryClient) {
  useEffect(() => {
    const onUnauthorized = (event: Event) => {
      const detail = (event as CustomEvent<UnauthorizedEventDetail>).detail;
      if (!detail || !isCurrentAuthGeneration(detail.generation)) return;
      if (detail.category !== "protected" && detail.category !== "session")
        return;
      const owner = beginAuthOperation("unauthorized", true);
      runAsAuthOwner(owner, () => {
        void queryClient.cancelQueries();
        queryClient.clear();
        queryClient.setQueryData(AUTH_ME_KEY, null);
        publishAuthEpoch(owner);
      });
      finishAuthOperation(owner);
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, [queryClient]);
}
