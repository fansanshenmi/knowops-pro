# 三个模拟故障的复现实验

此实验使用独立的 PostgreSQL、Redis、Celery Worker、Beat 和 LangGraph Checkpoint。诊断模型和向量由 Mock 提供，所有工单及知识片段均来自服务端合成登记表。测试不会调用外部模型或改变真实服务。脚本以两个隔离测试账号分别提交申请、模拟人工审批和人工验证，只适用于测试环境。

| 场景 | 诊断探针与知识来源 | 申请参数 | 验证标准 |
| --- | --- | --- | --- |
| S01 连接池耗尽 | 连接使用数、等待队列、数据库容量，S01.txt | `SET_CONFIG {"pool_size":20}` | 等待请求从 10 降至 0 |
| S02 订单缓存不一致 | 旧版本订单数，S02.md | `CLEAR_CACHE {"namespace":"orders"}` | 旧值从 1 降至 0，products 缓存不变 |
| S03 临时卡顿 | 健康探针超时次数，D06.txt | `RESTART {}` | 连续超时从 3 降至 0，重启计数增加一次 |

## 运行方法

在有非交互式 `sudo -n docker` 权限的 Linux 测试机上使用全新目录。脚本要求目录名匹配 `knowops-task08-[a-z0-9-]+`。首次启动会在隔离网络新建测试库、执行迁移并生成演练账号。凭据保存在受限的本地目录中。

```bash
mkdir -p ~/projects
cd ~/projects
git clone https://github.com/fansanshenmi/knowops-pro.git knowops-task08-demo-new
cd knowops-task08-demo-new
sudo -n docker build --target test -f backend/Dockerfile -t knowops-test:demo .
sudo -n docker pull pgvector/pgvector:pg16
sudo -n docker pull redis:7.4-alpine
bash scripts/validate_task08_vm.sh start-scenarios
bash scripts/validate_task08_vm.sh scenarios
```

最后一条命令在 API 容器内调用回环地址。每次调用均创建三个新工单及独立模拟资源，保留上次的历史记录。脚本逐项检查知识引用、诊断建议、审批完成后的效果、工单仍为处理中以及提交验证后才能解决和关闭。成功时每个场景输出一行，包含工单 ID、操作类型、操作 ID、SUCCESS、归零指标和 CLOSED。超时或断言失败时中止，不重试未知结果的写入。

结束实验后运行 `bash scripts/validate_task08_vm.sh stop` 停止该目录所属容器，保留数据与日志。旧版的 `audit` 只适用于 Task08 双工单浏览器演示。

## 真实浏览器联调

保持 start-scenarios 启动的环境运行。在 Windows 工作区根目录使用 Node 22、Edge 和 Playwright Core。将 DEMO_SSH_HOST 设置为已授权测试机的 SSH 别名，远端源码应在 ~/projects 下。按本地安装位置调整第一个参数。

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
node scripts/scenario_browser.mjs ./node_modules/playwright-core/index.mjs knowops-task08-demo-new frontend/dist validation-output
```

测试临时使用本机回环端口 18491 和 18492，启动 SSH 转发与 Vite 预览。两个独立的 Edge 会话使用本次生成的测试账号登录。运维人员新建 S03，审批人在 390 px 视口核对目标与参数后批准。测试再次打开原工单，检查健康状态、完成人工验证和关闭，并重新加载核对工单标题旁的终态。脚本结束时关闭预览、浏览器和转发。

场景环境只为诊断预置了固定向量和合成知识。需要验证完整知识上传、向量化与自然语言检索时，按[部署配置](release-deployment.md)使用已授权的服务。固定向量不适合衡量语义召回率。

## 手工核验与负例

1. Operator 从工作台选择场景，工单进入处理中后发起诊断。确认当前轮有知识引用、模拟日志、相关指标和资源版本。仅 `ACTIONABLE` 且诊断审核通过时才可申请模拟操作。
2. 使用独立 Reviewer 查看审批快照并批准或驳回。驳回时核对操作为 `SKIPPED`，资源版本不变。批准后等待后台执行完成，单独核对操作状态、健康状态和工单状态。
3. 在 S01 先申请模拟重启。即便重启成功，等待队列仍未消失，工单应保持处理中。重新诊断并按上表申请调整配置，再核对等待队列。由 Operator 填写验证结果，确认解决并关闭。
4. 对仍在处理中的工单，Operator 可调用 `POST /api/v1/tickets/{ticket_id}/simulation/reset`，请求体为 `{"expected_version":当前模拟资源版本}`。先通过同路径去掉 `/reset` 的 GET 读取版本。重置后工单版本和资源版本都增加，旧申请不得用于新状态。已关闭工单请重新创建。

诊断根据登记场景选择相关探针，模拟状态和日志保留在本地，模型只能接收原有合成白名单内容。缺少知识证据时流程终止于 `INSUFFICIENT_EVIDENCE`，没有可执行草案。当前指标不支持申请时给出 `NEEDS_MANUAL_REVIEW`，已健康的资源只给出 `ADVICE_ONLY`。模拟操作的原子性仅适用于同一个 PostgreSQL 事务中的资源和执行记录。
