# InsightSQL

> Turn natural-language questions into trustworthy SQL and charts — a Text-to-SQL agent with a semantic layer, schema linking, SQL guardrails, self-correction, and end-to-end tracing.

[![CI](https://github.com/lanmeifff/insight-sql/actions/workflows/ci.yml/badge.svg)](https://github.com/lanmeifff/insight-sql/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776ab?logo=python&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)

面向业务人员的「问数」Agent：用自然语言对 SQLite 业务库提问，系统完成 **语义层检索 → Schema Linking → Text-to-SQL → SQL 安全校验 → 只读执行 → 图表/结论生成**，全过程可追踪、可评测。

它不是"套壳聊天"：重点体现 **上下文工程、SQL 安全、失败自纠错、可观测与评测** 四件事。默认使用离线 Mock 规则引擎，clone 后零配置即可演示；也支持任意 OpenAI 兼容接口（OpenAI / DeepSeek / Moonshot / Ollama）。

> **Mock 声明**：默认 provider 是 `mock`，它只根据语义层与关键词拼装确定性 SQL，用于离线演示与 CI，**不代表真实模型的自然语言理解准确率**。接真实模型后才应引用真实评测指标。

![demo](docs/screenshot.png)

> 左侧为指标/示例目录，中间是「语义检索 → Schema Linking → SQL → 结果表格 → 图表」的完整回答，右侧是每一步的 Trace 详情（`docs/screenshot-trace.png`）。

---

## 目录

- [项目简介](#项目简介)
- [为什么值得做](#为什么值得做)
- [架构](#架构)
- [核心设计](#核心设计)
- [快速开始](#快速开始)
- [5 类演示问题与安全拦截](#5-类演示问题与安全拦截)
- [接入真实模型](#接入真实模型)
- [评测](#评测)
- [API](#api)
- [测试与 CI](#测试与-ci)
- [目录结构](#目录结构)
- [已知限制](#已知限制)
- [Roadmap](#roadmap)
- [License](#license)

## 项目简介

InsightSQL 把一个自然语言问题转换成可信的 SQL 与图表，并保留完整证据链：

- **语义层驱动**：指标口径、同义词、维度、表关系集中在 `config/semantic.yml`，prompt、图表与评测共用一份配置。
- **Schema Linking**：只把相关表/字段/指标口径拼进 prompt，并展示相比全量 schema 的 token 节省。
- **SQL 护栏**：`sqlglot` 解析 + 单语句校验 + 语句类型/危险函数/表白名单检查 + 自动 LIMIT。
- **失败自纠错**：guard 拒绝或执行报错时，把错误与上次 SQL 回填给模型，最多重试 2 次。
- **全链路 Trace**：每次请求写入 `runs` / `steps`，前端可看步骤耗时、tokens、成本与错误。
- **可评测**：28 条 golden set，按结果集多重集比较 execution accuracy，CLI 支持退出码与 JSON 报告。

## 为什么值得做

Text-to-SQL demo 很多，能上线的不多，难点不在"生成一条 SQL"：

1. **口径不一致**：销售额到底含不含退款？必须把业务口径沉淀成语义层，而不是每次让模型猜。
2. **上下文浪费**：整库 schema 塞进 prompt 又贵又容易被干扰，Schema Linking 是成本与准确率的关键杠杆。
3. **安全兜底**：LLM 会输出 DDL、多语句、系统表查询；只读连接之外还必须有 SQL 层护栏。
4. **可观测与回归**：线上失败要能定位到具体步骤，模型/提示词迭代要有结果集级别的离线评测。

InsightSQL 用尽量少的依赖把这条链路做完整，并明确标注 Mock 的边界，避免"用规则引擎假装模型准确率"。

## 架构

```mermaid
flowchart LR
    Q[用户问题] --> S[语义检索<br/>指标 / 维度 / 同义词]
    S --> L[Schema Linking<br/>相关表 / 字段 / join 裁剪]
    L --> P[Prompt 构造<br/>指标口径 + 输出 JSON 约束]
    P --> G[LLM<br/>Mock 规则引擎 / OpenAI 兼容]
    G --> J[JSON 解析<br/>sql / title / chart / explanation]
    J --> A{SQL 护栏<br/>sqlglot + 白名单}
    A -- 拒绝 --> R[错误回填<br/>最多重试 2 次]
    A -- 通过 --> E[只读执行<br/>mode=ro + 超时 + 200 行]
    E -- 执行失败 --> R
    E --> C[图表推断 + 结果摘要]
    C --> UI[SSE 时间线 / SQL / 表格 / ECharts]
    C --> DB[(runs / steps<br/>Trace 元数据库)]
    DB --> UI
    R --> G
```

## 核心设计

### 1. 语义层与 Schema Linking

`config/semantic.yml` 定义 5 张表、4 条关系、10 个指标、8 个维度：

- 指标带 `expression`、`base_table`、`requires`、口径说明与默认过滤（如 GMV 只统计 `paid`）。
- Schema Linking 通过指标/维度/表关键词命中 + join 路径补全选出相关表，只渲染裁剪后的 schema。
- 每次请求都会计算 `linked_tokens` 与 `full_tokens`，前端显示"相比全量 schema 节省 X% token"。

### 2. SQL 安全护栏（重点）

`app/core/guard.py` 使用 `sqlglot`（dialect=sqlite）做 AST 级校验：

- 必须恰好一条 SQL，根节点仅允许 `SELECT` / `UNION`；
- 禁止 DDL/DML/PRAGMA/ATTACH/事务/`SELECT INTO` 等写操作；
- 禁止 `load_extension`、`readfile`、`writefile` 等危险函数；
- 表名必须在业务库白名单内，CTE 名单独排除；
- 无 LIMIT 或 LIMIT 超过上限时自动包一层 `SELECT * FROM (...) LIMIT 200`；
- 拒绝空 SQL、多语句、注释注入与非法字符。

执行侧再加一层：SQLite URI `mode=ro`、`set_progress_handler` 超时（默认 3s）、`fetchmany` 最多 200 行。

### 3. 失败自纠错

pipeline 的每次尝试都记录 Trace。guard 拒绝、SQL 执行失败或 JSON 解析失败时，会把「上一次 SQL + 可读错误」作为新消息回填给模型重试，最多 2 次。前端时间线可以看到失败步骤，最终失败会返回可读原因而不是 500。

### 4. Trace 与评测

- 每次请求写 `runs` / `steps`：provider、model、tokens、cost、latency、attempts、错误码、SQL、结果与图表配置。
- `GET /api/runs/{id}` 返回瀑布流；前端右侧抽屉展示。
- 评测 CLI 对 golden set 逐题运行，expected_sql 只用于结果对比、不喂给模型；指标包括 `valid_sql_rate`、`execution_accuracy`、平均延迟、平均 tokens 与 Schema Linking token 节省。

## 快速开始

要求 Python 3.12，无需 Node.js、无需 API Key。

```bash
pip install -e ".[dev]"          # 1. 安装（建议先创建 venv）
python scripts/seed_demo.py --with-runs   # 2. 生成演示库 + 预置 3 条历史
uvicorn app.main:app --reload    # 3. 启动，打开 http://127.0.0.1:8000
```

> Windows PowerShell 激活虚拟环境：`.venv\Scripts\Activate.ps1`。
> Docker：`docker compose up --build`，启动前若库不存在会自动 seed。

真实 seed 输出示例：

```text
[seed] 业务库：D:\AiDevelopment\projects\insight-sql\data\demo.db
[seed] 生成完成：users=200, products=40, orders=3000, order_items=7507, refunds=200
[seed] 元数据库：D:\AiDevelopment\projects\insight-sql\data\meta.db
[seed] 示例问题：5 条；预置历史：3 条
[seed] 完成。启动：uvicorn app.main:app --reload
```

健康检查：

```bash
curl http://127.0.0.1:8000/api/health
```
```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "status": "ok",
    "version": "0.1.0",
    "provider": "mock",
    "model": "mock-rules-v1",
    "business_db_ready": true,
    "runs_recorded": 3
  }
}
```

## 5 类演示问题与安全拦截

首屏示例（SSE 实时时间线：语义检索 → Schema Linking → 生成 SQL → 安全校验 → 只读执行 → 摘要）：

| 类型 | 示例问题 | 图表 |
| --- | --- | --- |
| 时间趋势 | `2025 年每个月的 GMV 趋势` | 折线图 |
| 分组对比 | `2025 年各城市的 GMV` | 柱状图 |
| 占比 | `各品类的销售额占比` | 饼图 |
| 排名 | `销量前 5 的商品` | 柱状图 |
| 比率 KPI | `整体退款率是多少？` | KPI 卡片 |

请求示例：

```bash
curl -s http://127.0.0.1:8000/api/query \
  -H "Content-Type: application/json" \
  -d '{"question": "2025 年每个月的 GMV 趋势"}'
```

返回包含 `sql`、`title`、`summary`、`columns`、`rows`、`chart`、`schema_link`、`tokens`、`latency_ms` 等字段；SSE 端点 `POST /api/query/stream` 会推送 `event: step` / `event: result` / `event: error`。

恶意输入会被护栏拒绝（HTTP 400，`code=40010`，原因可读）：

```text
"DROP TABLE users"                  -> 仅允许 SELECT / UNION 只读查询
"SELECT * FROM users; DROP TABLE users;" -> 仅允许单条 SQL 语句，检测到多条语句（疑似注入）
"SELECT * FROM sqlite_master"       -> 不允许访问白名单外的表：sqlite_master
"SELECT load_extension('evil')"     -> 禁止调用危险函数：load_extension
```

## 接入真实模型

设置环境变量（或复制 `.env.example` 为 `.env`）后重启服务：

```bash
# DeepSeek（OpenAI 兼容）
export INSIGHTSQL_LLM_PROVIDER=openai
export INSIGHTSQL_OPENAI_BASE_URL=https://api.deepseek.com/v1
export INSIGHTSQL_OPENAI_API_KEY=sk-xxx
export INSIGHTSQL_MODEL=deepseek-chat
```

```powershell
# Windows PowerShell
$env:INSIGHTSQL_LLM_PROVIDER="openai"
$env:INSIGHTSQL_OPENAI_BASE_URL="https://api.deepseek.com/v1"
$env:INSIGHTSQL_OPENAI_API_KEY="sk-xxx"
$env:INSIGHTSQL_MODEL="deepseek-chat"
```

也支持 OpenAI（默认 `https://api.openai.com/v1`）、Moonshot 与本地 Ollama（`http://localhost:11434/v1`，Key 可填 `ollama`）。
`OpenAICompatClient` 会优先请求 `response_format={"type":"json_object"}`，遇到不支持该参数的服务自动降级为普通调用。

## 评测

```bash
python -m app.eval --dataset evals/golden.jsonl --provider mock --min-exec-accuracy 0.7
```

真实运行结果（Mock 规则引擎，2026-12-20，本机 Python 3.12 / 28 条 golden）：

```text
samples              : 28
valid SQL rate       : 100.00%
execution accuracy   : 100.00%
avg latency          : 26.0 ms
avg tokens / sample  : 1088
schema linking tokens: 10896 / 26460 (saved 58.8%)
```

- `valid SQL rate`：通过护栏并成功执行的样本占比。
- `execution accuracy`：与 expected_sql 的结果集按行多重集比较（浮点 6 位容差）一致的样本占比。
- **这组数字只说明规则引擎在 golden 题型上的自洽性，不代表真实模型能力。** 接入真实模型后请用同一命令复测：

```bash
python -m app.eval --dataset evals/golden.jsonl --provider openai \
  --model deepseek-chat --min-exec-accuracy 0.7
```

报告写入 `reports/eval-*.json`（已 gitignore）。CI 只跑 `--limit 3` 的 smoke，完整评测手动执行。

## API

| Method | Path | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 状态、provider、model、版本、业务库就绪情况 |
| GET | `/api/catalog` | 表 / 指标 / 维度 / 关系 / 示例问题 |
| GET | `/api/examples` | 首屏示例问题 |
| POST | `/api/query` | 同步问答，返回完整结果 |
| POST | `/api/query/stream` | SSE 步骤流（`step` / `result` / `error`） |
| GET | `/api/runs?limit=20` | 最近运行（1–100） |
| GET | `/api/runs/{run_id}` | run + steps 详情（Trace 瀑布流） |

统一响应 `{code, message, data}`；错误码集中在 `app/errors.py`，HTTP 状态与 code 语义一致（400/404/408/422/502/500）。

## 测试与 CI

```bash
ruff check .        # 零告警
pytest              # 90 passed（全部离线，使用 tmp_path 小库，不污染 data/）
```

覆盖：guard 全部攻击面、语义层解析、Schema Linking、Mock 各题型可执行性、执行器只读/超时/截断、pipeline 成功/guard 拒绝/执行失败自纠错/trace 落库、API（含 SSE）、评测指标与 CLI 退出码。

CI（`.github/workflows/ci.yml`）：push / PR 安装依赖 → ruff → pytest → seed → `python -m app.eval --limit 3 --min-exec-accuracy 0.8`。

## 目录结构

```text
insight-sql/
├─ app/
│  ├─ main.py config.py db.py models.py schemas.py errors.py
│  ├─ api/          routes_query.py routes_meta.py common.py
│  ├─ core/         semantic.py schema_link.py guard.py executor.py pipeline.py prompts.py chart.py
│  ├─ llm/          base.py openai_compat.py mock.py factory.py pricing.py
│  ├─ eval/         runner.py metrics.py __main__.py
│  └─ static/       index.html app.js styles.css vendor/echarts.min.js
├─ config/semantic.yml
├─ scripts/seed_demo.py
├─ evals/golden.jsonl
├─ tests/           guard / semantic / schema_link / mock / executor / pipeline / api / eval
├─ data/            运行时生成 demo.db / meta.db（gitignore）
├─ docs/            README 截图（由维护者补充）
├─ Dockerfile  docker-compose.yml  Makefile  pyproject.toml
├─ .env.example  .dockerignore
└─ .github/workflows/ci.yml
```

## 已知限制

- Mock provider 是确定性规则引擎，只覆盖 golden 题型；真实 NLU 能力需接真实模型后重新评测。
- 护栏做的是 SQL 结构/表白名单级安全，列名合法性依赖 SQLite 报错 + 自纠错；未做细粒度行级权限。
- 当前只支持 SQLite；元数据库为本地 SQLite，未做多实例并发与迁移工具。
- 图表固定 `x/y` 单系列配置，多维度结果会自动降级为只展示表格（避免误导）。
- 未包含登录/多租户/配额；生产化需补充鉴权、限流与审计。
- 成本估算基于内置单价表，模型价格变化时可能失真，未知模型按 0 计。

## Roadmap

- [ ] 列级 Schema Linking 与字段值采样（value linking）
- [ ] 多维结果的多系列图表与下钻
- [ ] 评测集扩展真实模型基线报告（按题型分层）
- [ ] 语义层版本化与线上口径变更审计
- [ ] PostgreSQL / DuckDB 执行后端

## License

MIT © 2026 方自豪 (lanmeifff)