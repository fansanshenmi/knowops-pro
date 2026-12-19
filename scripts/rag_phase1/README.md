# 第一阶段知识检索对照实验

## 数据

- [文档目录](corpus.json) 包括旧库 14 份资料和 [186 个新增合成场景](cases.txt)。每行是主题、现象、证据信号、建议、改写问题、英文表述。英文表述和改写问题不会写进手册。每份新手册使用相同的六节结构，按独立 Markdown 分隔线切片，长节仍使用原来的滑窗。原文位于 backend/app/knowledge/synthetic。
- [开发集](sets/dev.json) 包括历史 100 题。其余题由 [split.py](split.py) 对新增主题随机分组后生成，新增负例来自 [negatives.txt](negatives.txt)。同一份标准来源只属于一个集合。检索索引始终包括全部 200 份资料。
- [验证集](sets/validation.json) 和 [盲测集](sets/blind.json) 共用题型模板，不共享标准文档。独立性指未参与调参、按来源隔离，不意味着独立专家出题。正例标签来自生成时指定的来源，无法穷尽全部可能相关的资料。
- [分组种子](sets/manifest.json) 和 [冻结清单](freeze.json) 记录实际实验输入。冻结哈希将换行归一为 LF。不要重复生成已经冻结的文件。未来若根据本次结果调参，应使用新的独立题集。

## 运行

已有实验产物随仓库提供，可直接在本地复核，不需要 API 密钥。重新进行在线评估时，仅使用隔离的 knowops_test 库和登记的合成资料。需要已迁移的 PostgreSQL 与 pgvector、后台任务、Embedding 配置及新的知识存储目录。外部向量调用可能产生费用。

在线复测前确保目录中的 200 份文档都已发布，且没有其他活动文档。ingest.py 和 smoke.py 是原实验的可选 HTTP 脚本，依赖测试网络中的 ragweb:8080 和临时演示账号环境变量，默认 Compose 未提供该别名。ingest.py 仅导入新增 186 份，原 14 份需先通过知识库界面上传。

在已配置测试环境的 Linux 项目目录运行，每步成功后再继续。每次使用只读、可重复读事务审计文档及片段，再查询同一快照。结果写入知识存储目录的 phase1 子目录，已有结果不会覆盖。

```bash
export PYTHONPATH=backend
uv run python scripts/rag_phase1/benchmark.py dev
uv run python scripts/rag_phase1/benchmark.py validation
uv run python scripts/rag_phase1/benchmark.py blind
```

仅取回三份合成结果 JSON 放入 docs/rag-phase1。在项目根目录使用项目虚拟环境运行以下命令，重新计算各表并核验题号、标签和冻结哈希。

```powershell
$env:PYTHONPATH = "backend"
.venv/Scripts/python scripts/rag_phase1/report.py
```

## 计分

- 每题取最多五个片段，保留原始名次。每份标注文档仅第一次出现计相关。每个 hits 元素依次记录文档编号、从零开始的片段编号。
- Recall@K 对有证据题逐题计算命中来源占全部标注来源的比例，再宏平均。Precision@5 分母固定为 5，没返回的名次也占分母。MRR@5 取第一项正确结果的排名倒数，未命中计零。nDCG@5 按二值相关性和 log2 折损计分。
- 无证据题以空列表为正确拒答，正例空列表为误拒。返回了错误资料的正例计漏召回，不计误拒。引用核验与语义相关性分开。
- 每 10 条共用一次外部向量请求。每题将四种方案随机排序并串行运行。ms 从构造检索到返回排名，含数据库往返和 Python 处理，不含向量生成、HTTP、认证及引用审计。sequential_qps 按单次平均时延倒数估计，不代表并发承载量。
