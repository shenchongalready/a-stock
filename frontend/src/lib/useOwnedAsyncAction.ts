import { useEffect, useRef, useState } from "react";

export interface OwnedAsyncScope {
  scope: string | number;
  generation: number;
}

interface OwnedAsyncHandlers<T> {
  onStart?: () => void;
  onSuccess?: (value: T) => void;
  onError?: (error: unknown) => void;
  onSettled?: () => void;
}

interface RequestToken extends OwnedAsyncScope {
  request: number;
}

function sameScope(left: OwnedAsyncScope, right: OwnedAsyncScope) {
  return Object.is(left.scope, right.scope) && left.generation === right.generation;
}

/** 只裁定当前编辑器代次的本地结算；网络单飞与业务副作用仍归调用方。 */
export function useOwnedAsyncAction(owner: OwnedAsyncScope) {
  const ownerRef = useRef(owner);
  ownerRef.current = owner;
  const mountedRef = useRef(false);
  const sequenceRef = useRef(0);
  const activeRef = useRef<{ token: RequestToken; request: Promise<unknown> }>();
  const [pendingToken, setPendingToken] = useState<RequestToken>();

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      activeRef.current = undefined;
    };
  }, []);

  const run = <T,>(factory: () => Promise<T>, handlers: OwnedAsyncHandlers<T> = {}) => {
    const token = { ...ownerRef.current, request: ++sequenceRef.current };
    let request: Promise<T>;
    try {
      request = factory();
    } catch (error) {
      request = Promise.reject(error);
    }
    const previous = activeRef.current;
    if (previous?.request === request && !sameScope(previous.token, token)) return request;
    activeRef.current = { token, request };
    setPendingToken(token);
    handlers.onStart?.();
    const isOwned = () => activeRef.current?.token === token && activeRef.current.request === request;
    const isCurrent = () => mountedRef.current && isOwned() && sameScope(ownerRef.current, token);
    void request.then(
      (value) => {
        if (!isOwned()) return;
        const current = isCurrent();
        activeRef.current = undefined;
        if (!current) return;
        setPendingToken(undefined);
        handlers.onSuccess?.(value);
        handlers.onSettled?.();
      },
      (error: unknown) => {
        if (!isOwned()) return;
        const current = isCurrent();
        activeRef.current = undefined;
        if (!current) return;
        setPendingToken(undefined);
        handlers.onError?.(error);
        handlers.onSettled?.();
      },
    ).catch(() => undefined);
    return request;
  };

  return { pending: pendingToken != null && sameScope(owner, pendingToken), run };
}
