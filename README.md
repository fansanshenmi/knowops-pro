# KnowOps Pro

KnowOps Pro 用工单串联知识检索、多轮故障诊断、独立审批、模拟修复和人工验证。系统只允许登记的合成实验资料进入外部模型。模拟操作只写入 PostgreSQL 中该工单的演练资源，不会重启真实服务、清理真实缓存或修改系统配置。

## 从演练开始

1. 按[场景指南](docs/scenarios.md)准备隔离环境，在工作台选择连接池耗尽、缓存不一致或服务临时卡顿。每次创建独立工单。
2. 运维人员填写处理说明，点击「开始处理」和「发起诊断」。核对日志、指标与知识引用，必要时补充诊断，最多三轮。
3. 审核诊断结论后提交操作申请。独立审批人核对目标、参数、风险和资源版本，再批准或拒绝。
4. 等待后台处理。核对执行前后的指标，填写人工验证记录。验证通过后可解决并关闭工单。执行成功但指标未恢复时继续排查。

## 全流程

```mermaid
flowchart LR
 A[工单] --> B[日志和指标采集] --> C[知识检索] --> D[诊断报告]
 D --> E{证据充分且审核通过}
 E -->|否| B
 E -->|是| F[操作申请] --> G{独立审批}
 G -->|拒绝| H[跳过并记录]
 G -->|批准| I[模拟执行] --> J{人工验证}
 J -->|未恢复| B
 J -->|通过| K[解决并关闭]
```

Vue 3 工作台通过 FastAPI 访问工单与审批服务。LangGraph 管理诊断步骤，PostgreSQL 和 pgvector 保存业务记录、检查点与知识向量。Celery 使用 Redis 分发后台任务。

## 知识检索实验

使用 200 份合成运维文档、1,130 个片段和 500 条标注查询对比四种检索策略。在 150 条独立盲测题中，混合检索对 120 条有证据问题的 Recall@5 为 91.67%，当前规则重排序为 88.33%。两者均对 30 条无证据问题中的 25 条返回空结果。

[实验报告](docs/rag-phase1/README.md) · [逐题结果](docs/rag-phase1/blind.json) · [复现方法](scripts/rag_phase1/README.md)

## 文档

| 用途 | 入口 |
| --- | --- |
| 启动、迁移及回滚 | [部署与配置](docs/release-deployment.md) |
| 演练与负例 | [三种故障](docs/scenarios.md) · [知识库管理](docs/knowledge-ui.md) |
| 工程实现 | [工作流、并发和故障恢复](docs/operation-design.md) |
| 验收 | [自动化测试、真实模型与检索评估](docs/validation.md) |

## 本地检查

使用 Python 3.13、uv 和 Node.js 22。在仓库根目录运行以下命令。

```bash
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run pytest -q -m "not postgres"
npm ci --prefix frontend
npm run build --prefix frontend
```

完整集成测试需要独立的 PostgreSQL 测试库、pgvector 和 Redis。参见 [CI 配置](.github/workflows/backend.yml)。请勿将真实工单、个人信息或凭据用于演练。
