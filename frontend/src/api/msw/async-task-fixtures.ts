/** K-8 single-flight:异参冲突 409 + 同参复用成功(dispatch=null) + 续轮询。 */
export const asyncTaskConflictFixture = {
  detail: "task already running with different parameters: report.stock_analysis existing_task_id=5101",
};

export const stockAnalysisDispatchFixture = {
  task: { id: 5101, task_type: "report.stock_analysis", status: "queued", progress_current: 0, progress_total: 9 },
  dispatch: null,
};

export const catchUpDispatchFixture = {
  task: { id: 5151, task_type: "data.catch_up", status: "queued", progress_current: 0, progress_total: 1 },
  dispatch: null,
  plan: { mode: "catch_up" },
};

export const stockAnalysisTaskDoneFixture = {
  id: 5101,
  task_type: "report.stock_analysis",
  status: "succeeded",
  error_summary: null,
  result: { ts_code: "600519.SH", report_id: 901 },
};

export const catchUpTaskDoneFixture = {
  id: 5151,
  task_type: "data.catch_up",
  status: "succeeded",
  error_summary: null,
  result: { completed: true },
};
