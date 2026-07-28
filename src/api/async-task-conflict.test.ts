import { describe, expect, it } from "vitest";
import { ApiError } from "./client";
import { parseAsyncTaskConflict, resolveAsyncTaskId } from "./async-task-conflict";
import { asyncTaskConflictFixture } from "./msw/async-task-fixtures";

describe("K-8 async task conflict helper", () => {
  it("解析 409 detail 的 existing_task_id 并映射统一提示", () => {
    const conflict = parseAsyncTaskConflict(new ApiError("HTTP 409", 409, asyncTaskConflictFixture.detail));
    expect(conflict).toEqual({
      taskId: "5101",
      message: "同一资源已有任务运行中",
      actionLabel: "查看进行中任务",
    });
  });

  it("非 409/无 id 的 detail 不误接续", () => {
    expect(parseAsyncTaskConflict(new ApiError("HTTP 422", 422, asyncTaskConflictFixture.detail))).toBeNull();
    expect(parseAsyncTaskConflict(new ApiError("HTTP 409", 409, "task already running"))).toBeNull();
    expect(parseAsyncTaskConflict(new ApiError("HTTP 409", 409, { existing_task_id: 5101 }))).toBeNull();
  });

  it("dispatch=null 时权威取 task.id；旧 dispatch id 与 409 id 仅作回退", () => {
    expect(resolveAsyncTaskId({ task: { id: 7 }, dispatch: null })).toBe("7");
    expect(resolveAsyncTaskId({ task: null, dispatch: { task_id: "legacy-8" } })).toBe("legacy-8");
    expect(resolveAsyncTaskId(undefined, new ApiError("HTTP 409", 409, asyncTaskConflictFixture.detail))).toBe("5101");
  });
});
