# KnowOps Pro 部署与回滚

## 选择环境

快速验收使用[三场景脚本](scenarios.md)。它在隔离网络新建独立的 knowops_test 数据库，使用固定合成资料与模拟模型，无需外部服务密钥。回归测试须另外使用空库，不能在已有演示工单的环境中执行。两个流程都保留数据库与日志。

下面的 Compose 步骤用于已获部署授权的开发环境。新版本应有独立源码目录，保留旧目录、镜像、配置和备份。相同 Compose 项目名会复用已有服务和卷，在现有主机上切换前核对运行版本并安排维护窗口。演示机器不要把 8080、8000 或数据库端口开放到公网。

## 配置

使用 Docker Compose v2。在项目根目录准备已有私有配置或新的独立配置，参考 [示例](../.env.example)。不得覆盖已有文件。Compose 不自动载入额外的模型配置文件，通过受保护的运行环境注入配置，或在每条命令中显式指定相应的 `--env-file`。不要把真实密钥写入代码、命令行或日志。

| 配置 | 启用条件 |
| --- | --- |
| POSTGRES_DB、POSTGRES_USER、POSTGRES_PASSWORD | 本文示例的开发库和用户均为 knowops。使用独立的随机数据库密码 |
| JWT_SECRET_KEY | 至少 32 字节随机密钥，API 与后台使用同一套配置 |
| DIAGNOSTIC_DISPATCH_ENABLED、KNOWLEDGE_DISPATCH_ENABLED | 均设为 true。前者同时启用操作恢复任务 |
| DIAGNOSTIC_LLM_BACKEND、KNOWLEDGE_EMBEDDING_BACKEND | 真实模式均设为 api。mock 诊断仅允许数据库名以 _test 结尾 |
| DIAGNOSTIC_BASE_URL、EMBEDDING_BASE_URL | 已批准的阿里云 HTTPS 地址，路径以 /compatible-mode/v1 结尾 |
| DIAGNOSTIC_API_KEY、EMBEDDING_API_KEY | 由部署环境私下配置。只允许登记合成内容外发 |
| AGENT_CHECKPOINT_SCHEMA | 默认 agent_runtime，独立于业务表。显式初始化后再启动诊断 |
| OPERATION_APPROVAL_HOURS | 默认 24，可设 1 至 168。审批快照保存申请时确定的到期时间 |
| FRONTEND_PORT、BACKEND_PORT | 仅绑定回环地址，默认分别为 8080、8000 |
| DEMO_ADMIN_PASSWORD、DEMO_OPERATOR_PASSWORD、DEMO_REVIEWER_PASSWORD | 仅在授权的开发环境首次创建演示账号时配置，分别使用 12 到 128 个字符 |

## 迁移与启动

先核对配置和数据库。以下命令假设使用默认的开发库名、数据库用户名和 Checkpoint 名。

```bash
docker compose -p knowops-pro --profile web config -q
docker compose -p knowops-pro --profile web build
docker compose -p knowops-pro up -d postgres redis
docker compose -p knowops-pro exec -T postgres psql -X -U knowops -d knowops -c "SELECT current_database(), current_schema(), to_regclass('public.alembic_version'), to_regclass('agent_runtime.checkpoint_migrations')"
```

如版本表已存在，再查询 `SELECT version_num FROM public.alembic_version`。确认目标数据库、已有表和版本一致，完成备份及恢复演练。若缺少版本记录但已有业务表，停止迁移。旧版本先核对 0005 和 0007 的迁移前置条件。从 0007 升级到 0008 仅新增 simulation_resources、operations 和相关索引及约束。旧诊断缺少资源版本与指标，不可直接申请操作。

```bash
docker compose -p knowops-pro run --rm migrate
docker compose -p knowops-pro run --rm migrate alembic -c backend/alembic.ini check
docker compose -p knowops-pro run --rm migrate python scripts/init_agent_checkpoint.py --database knowops --schema agent_runtime
docker compose -p knowops-pro --profile web up -d backend worker beat frontend
docker compose -p knowops-pro --profile web ps
```

只有配置了演示账号且获准创建时才执行 `docker compose -p knowops-pro --profile tools run --rm seed`。已有同名账号冲突时会中止。用 admin 在[知识库](knowledge-ui.md)上传原样的 S01.txt、S02.md、D06.txt，等待索引生效。用 operator 创建演练工单，reviewer 独立审批。以实际模型返回的引用与报告为准，模型失败或证据不足时禁止继续提交操作。

前端入口为 [工作台](http://127.0.0.1:8080/#/dashboard)，Nginx 将 /api/ 转发给后端。检查 [API 就绪状态](http://127.0.0.1:8000/ready) 和 [接口文档](http://127.0.0.1:8000/docs)。就绪接口只检查数据库，仍须按场景核验后台消息、知识索引、审批和执行结果。

## 故障处理与回滚

1. 若审批后持续待执行，核查 DIAGNOSTIC_DISPATCH_ENABLED、Beat、Worker、Redis 和知识队列。先查操作 ID 和资源版本，避免另发新申请。
2. 恢复上一版本前冻结写入，停止本项目的任务调度，等待在途任务并核对未决操作。备份业务表、Checkpoint、知识文件与版本记录，保留新旧镜像和配置。
3. 在独立环境验证旧代码兼容性和备份可恢复性。0008 禁止自动降级。旧版本无法识别新操作时不得继续处理未决请求。需要恢复数据时先取得人工确认，在新的数据库及存储位置恢复，核对审计记录再切换。
4. 切换后重新验证身份、工单、检索、诊断和健康检查。禁止清空持久卷或重置旧数据库。
