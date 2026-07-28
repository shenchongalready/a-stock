import { act, render } from "@testing-library/react";
import { Toaster, toast } from "sonner";
import { afterEach, describe, expect, it, vi } from "vitest";

type Listener = EventListenerOrEventListenerObject;

function installVisibilityListenerProbe() {
  const nativeAdd = document.addEventListener.bind(document);
  const nativeRemove = document.removeEventListener.bind(document);
  const wrappers = new Map<Listener, EventListener>();
  const active = new Set<Listener>();
  let callbackCalls = 0;

  vi.spyOn(document, "addEventListener").mockImplementation(
    ((type: string, listener: Listener, options?: boolean | AddEventListenerOptions) => {
      if (type !== "visibilitychange") {
        nativeAdd(type, listener, options);
        return;
      }
      if (wrappers.has(listener)) throw new Error("visibility listener registered twice");
      const wrapped: EventListener = (event) => {
        callbackCalls += 1;
        if (typeof listener === "function") listener.call(document, event);
        else listener.handleEvent(event);
      };
      wrappers.set(listener, wrapped);
      active.add(listener);
      nativeAdd(type, wrapped, options);
    }) as typeof document.addEventListener,
  );

  vi.spyOn(document, "removeEventListener").mockImplementation(
    ((type: string, listener: Listener, options?: boolean | EventListenerOptions) => {
      if (type !== "visibilitychange") {
        nativeRemove(type, listener, options);
        return;
      }
      const wrapped = wrappers.get(listener);
      if (!wrapped) return;
      active.delete(listener);
      wrappers.delete(listener);
      nativeRemove(type, wrapped, options);
    }) as typeof document.removeEventListener,
  );

  return {
    activeCount: () => active.size,
    callbackCalls: () => callbackCalls,
  };
}

afterEach(() => {
  toast.dismiss();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("real Sonner Toaster lifecycle", () => {
  it("releases 50 visibility listeners after auto-close and dismiss, then cleans up on unmount", async () => {
    vi.useFakeTimers();
    vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    const probe = installVisibilityListenerProbe();
    expect(probe.activeCount()).toBe(0);
    const bodyChildrenBefore = document.body.children.length;
    const toastersBefore = document.querySelectorAll("[data-sonner-toaster]").length;
    const view = render(<Toaster position="top-right" richColors closeButton />);
    const mountedBodyChildren = document.body.children.length;

    const dismissIds: Array<string | number> = [];
    act(() => {
      for (let index = 0; index < 50; index += 1) {
        const options = { duration: index < 25 ? 40 : Infinity };
        const id =
          index % 2 === 0
            ? toast.success(`success-${index}`, options)
            : toast.error(`error-${index}`, options);
        if (index >= 25) dismissIds.push(id);
      }
    });
    await act(async () => vi.advanceTimersByTimeAsync(0));

    expect(document.querySelectorAll("[data-sonner-toast]")).toHaveLength(50);
    expect(probe.activeCount()).toBe(50);
    act(() => document.dispatchEvent(new Event("visibilitychange")));
    expect(probe.callbackCalls()).toBe(50);

    act(() => dismissIds.forEach((id) => toast.dismiss(id)));
    await act(async () => vi.advanceTimersToNextFrame());
    await act(async () => vi.advanceTimersToNextFrame());
    await act(async () => vi.advanceTimersByTimeAsync(500));

    const remainingToasts = Array.from(document.querySelectorAll("[data-sonner-toast]"));
    expect(
      remainingToasts.map((element) => element.textContent),
      "all auto-close and explicitly dismissed toasts must leave the DOM",
    ).toHaveLength(0);
    expect(document.body.children).toHaveLength(mountedBodyChildren);
    expect(probe.activeCount()).toBe(0);
    const completedCalls = probe.callbackCalls();
    act(() => document.dispatchEvent(new Event("visibilitychange")));
    expect(probe.callbackCalls()).toBe(completedCalls);

    let unmountToastId: string | number = "";
    act(() => {
      unmountToastId = toast.error("unmount-active-toast", { duration: Infinity });
    });
    await act(async () => vi.advanceTimersByTimeAsync(0));
    expect(document.querySelectorAll("[data-sonner-toast]")).toHaveLength(1);
    expect(probe.activeCount()).toBe(1);
    act(() => document.dispatchEvent(new Event("visibilitychange")));
    expect(probe.callbackCalls()).toBe(completedCalls + 1);
    const beforeUnmountDispatch = probe.callbackCalls();

    view.unmount();
    view.container.remove();
    expect(probe.activeCount()).toBe(0);
    expect(document.querySelectorAll("[data-sonner-toast]")).toHaveLength(0);
    expect(document.querySelectorAll("[data-sonner-toaster]")).toHaveLength(toastersBefore);
    expect(document.body.children).toHaveLength(bodyChildrenBefore);
    act(() => document.dispatchEvent(new Event("visibilitychange")));
    expect(probe.callbackCalls()).toBe(beforeUnmountDispatch);
    toast.dismiss(unmountToastId);
  });
});
