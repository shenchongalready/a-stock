# A-stock 后端

本仓保存 A-stock 后端服务及其契约、迁移和测试。

## 仓库边界

- **包含**：`src/` 后端代码、`alembic/` 迁移、`contracts/` 后端契约、`tests/` 后端测试。
- **不包含**：前端业务源码、生产部署与切流能力、密钥、日志、备份、截图和个人缓存。

## 目录

| 路径 | 用途 |
| --- | --- |
| `src/` | 后端应用、领域服务和基础设施 |
| `alembic/` | 数据库迁移定义 |
| `contracts/` | 后端公开契约产物 |
| `tests/` | 单元、集成和真库测试 |
| `scripts/` | 数据修复、因子研究和运维辅助脚本 |
| [Backend 文档入口](docs/README.md) | 当前架构、任务、契约与规范导航 |
| [Backend 工程与文档规范](docs/CODE-STANDARDS.md) | Backend 工程与文档规范 |

## 常用命令

```bash
pytest -m unit -q
git diff --check <base>...HEAD
```

开发者的逻辑测试不替代真库或运行态验证。

## 与前端的关系

- 后端仓输出 HTTP/事件/数据契约（`contracts/`）。
- 前端仓 `a-stock-frontend` 消费公开契约，不把前端源码复制进本仓。

当前模块边界见 [Backend 当前架构](docs/ARCHITECTURE.md)，未完成事项见 [Backend 未完成任务](docs/TASKS.md)。
