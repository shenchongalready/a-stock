type RequestLedgerEntry = Readonly<{
  order: number;
  method: string;
  url: string;
}>;

export function deferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

export function createRequestLedger() {
  const records: RequestLedgerEntry[] = [];
  return {
    record(input: RequestInfo | URL, init?: RequestInit) {
      const request = input instanceof Request ? input : null;
      const entry = Object.freeze({
        order: records.length + 1,
        method: (init?.method ?? request?.method ?? "GET").toUpperCase(),
        url: request?.url ?? String(input),
      });
      records.push(entry);
      return entry;
    },
    get entries(): readonly RequestLedgerEntry[] {
      return records.slice();
    },
  };
}

export function observeUnhandledRejections() {
  let count = 0;
  let disposed = false;
  const listener = () => {
    count += 1;
  };
  window.addEventListener("unhandledrejection", listener);
  return {
    get count() {
      return count;
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      window.removeEventListener("unhandledrejection", listener);
    },
  };
}
