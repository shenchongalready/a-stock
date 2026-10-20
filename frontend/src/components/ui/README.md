# components/ui — atoms(零业务依赖)

最底层共享原语,**禁依赖 features/api**。改一处全站生效。
清单(P1 建,实测重复数见 FRONTEND_DEV_GUIDE §2.5):
`<Num>`(等宽 tabular-nums + 红涨绿跌,强制)、`<Label>`/`<Meta>`、`<Dot>`、`<Tag>`/`<Badge>`、`<Button>`、`<Placeholder>`(P0 已建,页面占位空态)。
