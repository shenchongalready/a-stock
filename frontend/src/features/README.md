# features — 各业务域 organisms + 专属 hook

按域分目录:`today / symbol / market / decision / portfolio / discover / lab / ops`。
每域放该页的 organisms(区块大组件)+ 专属 hook/adapter/schema。
依赖单向:`features` 可依赖 `components` + `api` + `lib`,**禁跨页 import、禁反向被 components 依赖**。
页面(`pages/`)只组合 features 的 organisms + 接 hook,零样式零取数。

> P2 逐页建(MVP v1:today / symbol / market 先行)。
