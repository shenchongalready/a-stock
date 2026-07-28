import { asyncTaskConflictFixture } from "@/api/msw/async-task-fixtures";
import { ApiError } from "@/api/client";
import { parseAsyncTaskConflict } from "@/api/async-task-conflict";
import { AsyncTaskConflictNotice } from "./AsyncTaskConflictNotice";

const conflict = parseAsyncTaskConflict(new ApiError("HTTP 409", 409, asyncTaskConflictFixture.detail));

export const States = () => (
  <div className="grid w-[760px] gap-sp-4 rounded-card bg-page p-sp-4">
    <AsyncTaskConflictNotice conflict={conflict} />
    <div className="rounded-card bg-dark p-sp-4">
      <AsyncTaskConflictNotice conflict={conflict} onDark />
    </div>
  </div>
);
