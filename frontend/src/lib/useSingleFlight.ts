import { useCallback, useRef } from "react";

type OperationFactory<T> = () => Promise<T>;

/** Instance-local synchronous first-intent guard for async operations. */
export function useSingleFlight() {
  const registry = useRef(new Map<string, Promise<unknown>>());

  const run = useCallback(<T>(key: string, operationFactory: OperationFactory<T>): Promise<T> => {
    const existing = registry.current.get(key);
    if (existing) return existing as Promise<T>;

    const operation = operationFactory();
    registry.current.set(key, operation);
    const release = () => {
      if (registry.current.get(key) === operation) registry.current.delete(key);
    };
    void operation.then(release, release);
    return operation;
  }, []);

  return { run };
}
