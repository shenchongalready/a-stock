export const AUTH_EPOCH_CHANNEL = "a-stock-auth-epoch";
export const AUTH_EPOCH_STORAGE_KEY = "a_stock_auth_epoch";

interface AuthEpochMessage {
  type: "auth-epoch";
  epoch: string;
}

interface BroadcastChannelLike {
  postMessage(message: unknown): void;
  addEventListener(type: "message", listener: (event: MessageEvent) => void): void;
  removeEventListener(type: "message", listener: (event: MessageEvent) => void): void;
  close(): void;
}

type BroadcastChannelConstructor = new (name: string) => BroadcastChannelLike;

interface EventTargetLike {
  addEventListener(type: "storage", listener: (event: StorageEvent) => void): void;
  removeEventListener(type: "storage", listener: (event: StorageEvent) => void): void;
}

interface StorageLike {
  setItem(key: string, value: string): void;
}

export interface AuthEpochBridgeOptions {
  BroadcastChannel?: BroadcastChannelConstructor | null;
  eventTarget?: EventTargetLike;
  storage?: StorageLike;
}

export interface AuthEpochBridge {
  publish(epoch: string): void;
  dispose(): void;
}

function parseMessage(value: unknown): AuthEpochMessage | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (Object.keys(record).length !== 2 || record.type !== "auth-epoch" || typeof record.epoch !== "string") return null;
  if (!record.epoch || record.epoch.length > 160) return null;
  return { type: "auth-epoch", epoch: record.epoch };
}

/** BroadcastChannel 优先；缺失时仅用一个 localStorage key 作 storage-event 兼容。 */
export function createAuthEpochBridge(
  onEpoch: (epoch: string) => void,
  options: AuthEpochBridgeOptions = {},
): AuthEpochBridge {
  const defaultWindow = typeof window === "undefined" ? undefined : window;
  const BroadcastCtor = options.BroadcastChannel === undefined
    ? (typeof BroadcastChannel === "undefined" ? null : BroadcastChannel)
    : options.BroadcastChannel;
  const eventTarget: EventTargetLike | undefined = options.eventTarget
    ?? (defaultWindow as unknown as EventTargetLike | undefined);
  const storage: StorageLike | undefined = options.storage
    ?? (typeof localStorage === "undefined" ? undefined : localStorage);
  let lastEpoch: string | null = null;

  const accept = (value: unknown) => {
    const message = parseMessage(value);
    if (!message || message.epoch === lastEpoch) return;
    lastEpoch = message.epoch;
    onEpoch(message.epoch);
  };

  if (BroadcastCtor) {
    const channel = new BroadcastCtor(AUTH_EPOCH_CHANNEL);
    const onMessage = (event: MessageEvent) => accept(event.data);
    channel.addEventListener("message", onMessage);
    return {
      publish(epoch) {
        if (epoch === lastEpoch) return;
        lastEpoch = epoch;
        channel.postMessage({ type: "auth-epoch", epoch } satisfies AuthEpochMessage);
      },
      dispose() {
        channel.removeEventListener("message", onMessage);
        channel.close();
      },
    };
  }

  const onStorage = (event: StorageEvent) => {
    if (event.key !== AUTH_EPOCH_STORAGE_KEY || !event.newValue) return;
    try {
      accept(JSON.parse(event.newValue));
    } catch {
      // 非本协议 storage 内容静默忽略，绝不影响认证态。
    }
  };
  eventTarget?.addEventListener("storage", onStorage);
  return {
    publish(epoch) {
      if (epoch === lastEpoch) return;
      lastEpoch = epoch;
      storage?.setItem(AUTH_EPOCH_STORAGE_KEY, JSON.stringify({ type: "auth-epoch", epoch } satisfies AuthEpochMessage));
    },
    dispose() {
      eventTarget?.removeEventListener("storage", onStorage);
    },
  };
}
