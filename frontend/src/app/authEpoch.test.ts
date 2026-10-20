import { describe, expect, it, vi } from "vitest";
import { AUTH_EPOCH_STORAGE_KEY, createAuthEpochBridge } from "./authEpoch";

class FakeChannel {
  static instances: FakeChannel[] = [];
  readonly listeners = new Set<(event: MessageEvent) => void>();
  readonly posted: unknown[] = [];
  closed = false;

  constructor(readonly name: string) {
    FakeChannel.instances.push(this);
  }

  postMessage(message: unknown) {
    this.posted.push(message);
    FakeChannel.instances.filter((peer) => peer !== this && peer.name === this.name).forEach((peer) => {
      peer.listeners.forEach((listener) => listener(new MessageEvent("message", { data: message })));
    });
  }

  addEventListener(_type: "message", listener: (event: MessageEvent) => void) {
    this.listeners.add(listener);
  }

  removeEventListener(_type: "message", listener: (event: MessageEvent) => void) {
    this.listeners.delete(listener);
  }

  close() {
    this.closed = true;
  }
}

describe("auth epoch transport", () => {
  it("BroadcastChannel 只传安全 epoch，同 epoch 去重并在 dispose 后释放", () => {
    FakeChannel.instances = [];
    const received = vi.fn();
    const first = createAuthEpochBridge(() => undefined, { BroadcastChannel: FakeChannel });
    const second = createAuthEpochBridge(received, { BroadcastChannel: FakeChannel });

    first.publish("epoch-1");
    first.publish("epoch-1");
    expect(received).toHaveBeenCalledTimes(1);
    expect(FakeChannel.instances[0]?.posted).toEqual([{ type: "auth-epoch", epoch: "epoch-1" }]);
    expect(Object.keys(FakeChannel.instances[0]?.posted[0] as object).sort()).toEqual(["epoch", "type"]);

    second.dispose();
    first.publish("epoch-2");
    expect(received).toHaveBeenCalledTimes(1);
    expect(FakeChannel.instances[1]?.closed).toBe(true);
    first.dispose();
  });

  it("BroadcastChannel 缺失时 storage fallback 等价，且只占一个固定 key", () => {
    let listener: ((event: StorageEvent) => void) | undefined;
    const eventTarget = {
      addEventListener: vi.fn((_type: "storage", next: (event: StorageEvent) => void) => { listener = next; }),
      removeEventListener: vi.fn((_type: "storage", next: (event: StorageEvent) => void) => {
        if (listener === next) listener = undefined;
      }),
    };
    const storage = { setItem: vi.fn() };
    const received = vi.fn();
    const bridge = createAuthEpochBridge(received, { BroadcastChannel: null, eventTarget, storage });

    bridge.publish("epoch-fallback");
    expect(storage.setItem).toHaveBeenCalledWith(
      AUTH_EPOCH_STORAGE_KEY,
      JSON.stringify({ type: "auth-epoch", epoch: "epoch-fallback" }),
    );
    listener?.(new StorageEvent("storage", {
      key: AUTH_EPOCH_STORAGE_KEY,
      newValue: JSON.stringify({ type: "auth-epoch", epoch: "epoch-remote" }),
    }));
    listener?.(new StorageEvent("storage", {
      key: AUTH_EPOCH_STORAGE_KEY,
      newValue: JSON.stringify({ type: "auth-epoch", epoch: "epoch-remote" }),
    }));
    expect(received).toHaveBeenCalledTimes(1);

    bridge.dispose();
    expect(eventTarget.removeEventListener).toHaveBeenCalledTimes(1);
    expect(listener).toBeUndefined();
  });
});
