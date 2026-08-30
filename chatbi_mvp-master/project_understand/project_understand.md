# ChatBI MVP 端到端业务链路

> 本文依据当前代码梳理“用户自然语言问题进入系统后，经过哪些模块、每一步输出什么、如何交给下游，以及最终怎样返回给用户”。目录职责请配合 [project_struct.md](./project_struct.md) 阅读。

## 一、先看结论：系统有两条业务链路

### 1. 常规 Text2SQL 查询链路

这是 Web 页面、同步 API 和 `main.py` CLI 使用的主链路：

```mermaid
flowchart LR
    U[用户自然语言问题] --> A[api_service.py / main.py]
    A --> R[runtime_factory.py<br/>装配运行组件]
    R --> Q[query_parser.py<br/>输入校验]
    Q --> I[指标识别<br/>RAG优先 关键词兜底]
    I --> P[prompt_builder.py]
    P --> S[Schema Linking<br/>表 字段 Join]
    S --> L[llm_client.py<br/>生成 SQL]
    L --> SEC[database.py 和 security.py<br/>SQL安全与行权限]
    SEC --> DB[MySQL数据库]
    DB --> MASK[security.py<br/>结果脱敏]
    MASK --> F[result_formatter.py]
    F --> O[main.py 结果字典]
    O --> API[api_service.py<br/>JSON 或 SSE]
    API --> U
```

### 2. 复杂分析 Agent 链路

这是 `agent_planner.py` CLI 使用的多步骤分析链路：

```mermaid
flowchart LR
    U[复杂分析问题] --> QD[query_decomposer.py<br/>拆分子任务]
    QD --> PG[PlanGenerator<br/>生成执行步骤]
    PG --> SE[StepExecutor<br/>顺序执行]
    SE --> CBI[ChatBISystem.run<br/>每一步走一次 Text2SQL]
    CBI --> STORE[内存/临时表<br/>保存中间结果]
    STORE --> SE
    SE --> SUM[ResultSummarizer<br/>执行摘要]
    SUM --> REP[report_generator.py<br/>分析报告]
    REP --> OUT[Agent 最终 JSON]
```

目前 FastAPI 只暴露常规 Text2SQL 查询接口，**没有暴露 Agent 报告接口**。Agent 需要从 `agent_planner.py` 命令行入口运行。

---

## 二、常规 Text2SQL 主链路总表

| 阶段 | 模块 | 接收的主要输入 | 产生的主要输出 | 交给谁 |
|---|---|---|---|---|
| 1 | `static/index.html` / API / CLI | 用户自然语言问题 | HTTP 请求或字符串 | `api_service.py` / `main.py` |
| 2 | `api_service.py` | `QueryRequest`、请求头 | `UserContext`、功能开关字典 | `ChatBISystem.run/run_stream` |
| 3 | `runtime_factory.py` | 应用配置、`source_id` | `AppRuntime` | `main.py` |
| 4 | `query_parser.py` | 问题字符串 | `{"original_question": str, "is_valid": bool}` | `main.py` 校验分支 |
| 5 | 指标检索 | 问题、指标开关 | `detected_indicators`、`indicator_block` | `prompt_builder.py` |
| 6 | `schema_linker.py`（可选） | 问题 | 动态 Schema 字符串 | `prompt_builder.py` |
| 7 | `prompt_builder.py` | 问题、Schema、规则、示例、指标知识 | `(system_msg, prompt)` | `llm_client.py` |
| 8 | `llm_client.py` | 系统消息、完整 Prompt | SQL 字符串或 SQL 文本片段 | `main.py` |
| 9 | `security.py` | SQL、用户权限上下文 | 安全 SQL `secured_sql` | `database.py` |
| 10 | `database.py` | `secured_sql` | `(columns, rows)`、查询元数据 | `main.py` |
| 11 | `result_formatter.py` | 列名和结果行 | 文本表格 `formatted` | `main.py` |
| 12 | `main.py` | SQL、结果、元数据 | 成功或失败字典 | API / CLI |
| 13 | `api_service.py` | `main.py` 结果 | JSON 响应或 SSE 事件 | 浏览器/调用方 |

---

## 三、常规主链路逐步拆解

### 第 1 步：用户问题进入系统

系统有三个入口。

#### Web 页面

[static/index.html](../static/index.html) 默认向流式接口发送 POST 请求：

```json
{
  "question": "查询上个月的收入"
}
```

接口地址：

```text
POST /api/v1/query/stream
```

页面使用 `fetch()` 读取响应流，而不是使用只支持 GET 的原生 `EventSource`。

#### 同步 API

调用：

```text
POST /api/v1/query
```

完整请求体结构由 `QueryRequest` 定义：

```json
{
  "question": "查询上个月的收入",
  "use_few_shot": null,
  "use_rules": null,
  "use_guards": null,
  "use_indicator_knowledge": null,
  "use_schema_linking": null,
  "use_indicator_rag": null,
  "source_id": null,
  "user_id": null,
  "user_role": null,
  "user_region": null
}
```

其中功能开关传 `null` 表示使用系统默认值；显式传 `false` 才表示关闭。

#### CLI

`main.py` 可以直接接收问题：

```text
uv run python main.py "查询上个月的收入"
```

CLI 不经过 FastAPI，直接调用 `ChatBISystem.run()`。

---

### 第 2 步：API 构造用户权限和查询选项

[api_service.py](../api_service.py) 的中间件先从请求头建立用户上下文：

```text
x-user-id
x-user-role
x-user-region
```

生成：

```python
UserContext(
    user_id="demo_admin",
    role="admin",
    region=None,
    allowed_regions=[],
)
```

请求体里的 `user_id`、`user_role`、`user_region` 会覆盖请求头里的对应值。

`_resolve_query_options()` 再将请求级开关和 `APP_CONFIG["features"]` 合并，得到：

```python
{
    "use_few_shot": True,
    "use_rules": True,
    "use_guards": True,
    "use_indicator_knowledge": True,
    "use_schema_linking": False,
    "use_indicator_rag": False,
}
```

以上是当前环境变量未覆盖时的默认值。API 将问题、权限上下文、数据源和开关传入：

```python
system.run(
    user_question=payload.question,
    source_id=payload.source_id,
    security_context=user_context,
    **query_options,
)
```

流式接口则调用 `system.run_stream()`。

---

### 第 3 步：运行时组件装配

[runtime_factory.py](../runtime_factory.py) 根据 `APP_CONFIG` 和 `source_id` 构造：

```python
AppRuntime(
    source_id="mysql_main",
    parser=QueryParser(),
    llm=LLMClient(),
    db=DatabaseClient(...),
    formatter=ResultFormatter(),
    indicator_knowledge=IndicatorKnowledge(),
)
```

业务含义：

- `source_id` 没传时使用默认数据源。
- 和默认数据源相同时复用系统已有运行时。
- 请求指定其他数据源时，`main.py` 会通过工厂重新装配对应的 `DatabaseClient`。
- 指标 RAG 和 Schema Linking 的向量组件没有放进 `AppRuntime`，而是在需要时动态导入。

---

### 第 4 步：解析和校验用户问题

[query_parser.py](../query_parser.py) 当前只做去除首尾空白和空值校验。

输入：

```python
"  查询上个月的收入  "
```

输出：

```python
{
    "original_question": "查询上个月的收入",
    "is_valid": True,
}
```

`validate()` 输出：

```python
True
```

需要注意：当前 `main.py` 只使用解析结果中的 `is_valid` 做校验，后续指标检索和 Prompt 构造仍使用传入的 `user_question`，并没有使用 `parsed["original_question"]` 替换原问题。

空问题会在这里直接返回：

```python
{
    "success": False,
    "error": "输入问题为空",
    "error_type": "validation",
}
```

API 自身还有 Pydantic 的 `min_length=1` 校验，所以 Web 请求可能在进入 `main.py` 前就被拦截。

---

### 第 5 步：识别指标并生成指标知识块

`main.py` 的 `_resolve_indicator_context()` 统一选择指标路径。

#### 路径选择

```text
use_indicator_rag=True
    → 优先调用 indicator_retriever.py
    → RAG 有结果：直接使用 RAG 结果
    → RAG 空结果或异常，并且 use_indicator_knowledge=True：关键词匹配兜底

use_indicator_rag=False 且 use_indicator_knowledge=True
    → 直接调用 indicator_knowledge.py

两个开关都关闭
    → 返回 ([], "")
```

RAG 结果和关键词结果不会同时拼接。主链路最终只保留一个 `indicator_block`。

#### 指标 RAG 路径

[indicator_retriever.py](../indicator_retriever.py) 使用：

```text
用户问题
  → Embedding
  → ChromaDB 指标索引
  → Top K 相似指标
  → 分数阈值过滤
  → depends_on 依赖指标扩展
  → 指标知识字符串
```

`retrieve_indicators()` 的结果形态：

```python
[
    {
        "name": "收入",
        "score": 0.86,
        "level": "...",
        "definition": "不含税销售收入，财务口径的销售额",
        "formula": "SUM(o.net_amount * r.rate_to_cny)",
        "sql_template": "...",
        "data_source": "...",
        "depends_on": [],
        "notes": "...",
        "is_dependency": False,
    }
]
```

其中分数是示意值，实际值由 Embedding 检索决定。

#### 旧版关键词路径

[indicator_knowledge.py](../indicator_knowledge.py) 从 `indicators.json` 建立“名称/别名 → 标准指标名”映射，用字符串包含判断命中指标，并追加一层直接依赖。

#### 统一输出

无论来自哪条路径，最终都返回：

```python
(
    ["收入"],
    '''【指标知识】

    指标：收入
      定义：不含税销售收入，财务口径的销售额
      计算公式：SUM(o.net_amount * r.rate_to_cny)
      数据来源：...
      强制过滤：o.order_status = 'completed'
    ''',
)
```

对应变量：

```python
detected_indicators  # list[str]，用于响应 metadata
indicator_block      # str，传给 prompt_builder.py
```

---

### 第 6 步：Schema Linking 检索相关表、字段和 Join

Schema Linking 由 `use_schema_linking` 控制，实际入口位于 [prompt_builder.py](../prompt_builder.py) 内部。

如果开关关闭，直接使用 `prompt_builder.py` 中的静态全量 `SCHEMA`。

如果开关开启，则调用 [schema_linker.py](../schema_linker.py)：

其三个核心子模块分别是 [table_retriever.py](../table_retriever.py)（表召回）、[field_matcher.py](../field_matcher.py)（字段匹配）和 [join_resolver.py](../join_resolver.py)（锚表与 Join 路径推理）。

```text
用户问题
  → table_retriever.py：召回相关表
  → 指标型问题事实表兜底
  → join_resolver.select_anchor()：选择 SQL FROM 锚表
  → field_matcher.py：在候选表范围内匹配字段
  → join_resolver.resolve_joins()：用 BFS 推导 Join 路径
  → schema_linker.py：组装动态精简 Schema
```

#### 表召回输出

```python
[
    {
        "table_name": "sales_orders",
        "score": 0.82,
        "description": "销售订单事实表...",
        "domain": "事实表",
        "key_fields": "order_id, customer_id, product_id, ...",
    }
]
```

相似度是示意值。指标型问题如果没有正确召回事实表，`_ensure_fact_table_for_metric()` 会结合关键词规则补充最相关事实表。

#### 字段匹配输出

```python
[
    {
        "field_key": "sales_orders.net_amount",
        "table": "sales_orders",
        "field": "net_amount",
        "score": 0.91,
        "description": "订单不含税金额...",
        "rule_applied": "...",
    }
]
```

字段分数和部分描述是示意，实际内容来自 `FIELD_METADATA`、向量相似度及业务规则。

#### Join 推理输出

```python
{
    "anchor": "sales_orders",
    "joins": [
        {
            "from_table": "sales_orders",
            "to_table": "exchange_rates",
            "join_type": "LEFT JOIN",
            "on_clause": "...",
        }
    ],
    "sql_fragment": "sales_orders\nLEFT JOIN exchange_rates ON ...",
    "unreachable": [],
}
```

#### Schema Linking 总输出

`schema_link()` 返回：

```python
{
    "tables": [...],
    "fields": [...],
    "anchor": "sales_orders",
    "join_path": {...},
    "dynamic_schema": "表：sales_orders...\n表间关联：...",
    "metadata": {
        "table_count": 2,
        "field_count": 6,
        "join_count": 1,
        "has_unreachable": False,
    },
}
```

真正交给 Prompt 的只有其中的：

```python
dynamic_schema  # str
```

如果向量检索异常、没有召回表或动态 Schema 为空，`build_prompt()` 会静默回退到静态全量 `SCHEMA`，不会让整次查询失败。

> 指标 RAG 和 Schema Linking 是两套独立检索：指标 RAG 检索“业务指标定义”，Schema Linking 检索“数据库表和字段”。

---

### 第 7 步：拼接完整 Prompt

[prompt_builder.py](../prompt_builder.py) 接收：

```python
build_prompt(
    user_question="查询上个月的收入",
    use_few_shot=True,
    use_rules=True,
    use_guards=True,
    indicator_knowledge=indicator_block,
    use_schema_linking=True,
)
```

返回一个二元组：

```python
(
    system_msg,  # str：模型角色与总体行为要求
    prompt,      # str：完整用户 Prompt
)
```

Prompt 的实际拼接顺序：

```text
【数据库Schema】
静态全量 Schema 或动态精简 Schema

【关键业务规则】                 use_rules=True 时加入

【示例】                         use_few_shot=True 时加入

【常见错误防护】                 use_guards=True 时加入

【指标知识】                     indicator_block 非空时加入

【用户问题】
用户原始问题

【要求】
只输出 SQL、使用 MySQL、遵循口径、保证 SQL 完整等
```

这里的 `indicator_knowledge` 参数只是一个字符串插槽，不负责检索，也不知道知识来自 RAG 还是关键词匹配。

---

### 第 8 步：LLM 生成 SQL

[llm_client.py](../llm_client.py) 将：

```python
system_msg: str
prompt: str
```

发送给 OpenAI 兼容的 Chat Completions 接口。

#### 同步模式

`generate_sql()` 调用 `generate_text()`，然后去掉模型可能返回的 Markdown SQL 代码块标记。

模型原始输出可能是：

````text
```sql
SELECT ...
```
````

清理后输出：

```python
"SELECT ..."  # str
```

#### 流式模式

`generate_sql_stream()` 连续 yield 增量字符串：

```python
"SELECT "
"SUM("
"o.net_amount"
" ..."
```

`main.py` 一边把每个片段包装成 `sql_chunk` SSE 事件，一边保存到 `sql_parts`；模型结束后再拼接并清理 Markdown 标记，得到完整 SQL。

---

### 第 9 步：SQL 安全处理、数据库执行和结果脱敏

[database.py](../database.py) 的 `execute()` 接收：

```python
sql: str
user: UserContext
```

#### 9.1 SQL 安全处理

执行数据库前先调用 [security.py](../security.py)：

```text
LLM 生成 SQL
  → 去除代码块、首尾空白和末尾分号
  → 拒绝多语句
  → 拒绝 INSERT/UPDATE/DELETE/DROP 等危险关键字
  → 只允许 SELECT 或 WITH
  → 根据角色追加行级过滤条件
  → 得到 secured_sql
```

例如销售角色查询客户表时，可能把：

```sql
SELECT customer_name FROM dim_customers
```

变成：

```sql
SELECT customer_name FROM dim_customers WHERE dim_customers.region = '华东'
```

#### 9.2 执行 SQL

`DatabaseClient` 从轻量连接池取得连接并执行 `secured_sql`，输出：

```python
(
    ["month", "revenue"],
    [
        ("2026-07", 123456.78),
    ],
)
```

第一个元素是 `columns: list[str]`，第二个元素是 `results: list[tuple]`。上面的数值仅用于展示数据形态。

#### 9.3 慢查询记录

超过阈值时会额外执行 `EXPLAIN`，并写入：

```python
db.last_query_info = {
    "sql": secured_sql,
    "duration_ms": 235.6,
    "slow_query": True,
    "explain_plan": [...],
}
```

#### 9.4 结果脱敏

数据库返回后，`mask_result()` 根据用户角色把敏感列替换为：

```python
"***"
```

最终 `DatabaseClient.execute()` 返回的是已经脱敏的结果行。

> `main.py` 成功结果里的 `sql` 是 LLM 生成并清理后的 SQL；数据库实际执行的可能是安全模块追加权限条件后的 `secured_sql`。实际执行 SQL 记录在 `db.last_query_info["sql"]` 中，但当前 API 响应没有单独返回这个字段。

---

### 第 10 步：格式化查询结果

[result_formatter.py](../result_formatter.py) 接收：

```python
columns = ["month", "revenue"]
results = [("2026-07", 123456.78)]
```

返回文本表格：

```text
---------+-----------
month    |revenue    
---------+-----------
2026-07  |123456.78  
---------+-----------
```

无数据时返回：

```python
"查询结果为空"
```

`formatted` 主要供 CLI 和同步 API 使用；流式前端使用结构化的 `columns + rows` 自己渲染 HTML 表格。

---

### 第 11 步：main.py 汇总业务结果

#### 同步成功结果

`ChatBISystem.run()` 返回内部结果字典：

```python
{
    "success": True,
    "sql": "SELECT ...",
    "columns": ["month", "revenue"],
    "results": [("2026-07", 123456.78)],
    "formatted": "...文本表格...",
    "metadata": {
        "detected_indicators": ["收入"],
        "model": "gpt-4",
        "used_few_shot": True,
        "used_rules": True,
        "used_guards": True,
        "used_indicator_knowledge": True,
        "used_schema_linking": False,
        "used_indicator_rag": False,
        "source_id": "mysql_main",
        "security_role": "admin",
        "security_region": None,
        "row_count": 1,
        "db_duration_ms": 12.3,
        "db_slow_query": False,
        "db_explain_plan": [],
    },
}
```

示例模型名、耗时和业务数据仅用于说明形态。

需要注意：`used_indicator_knowledge` 和 `used_indicator_rag` 记录的是开关状态，不一定代表实际命中了哪条路径。例如两个开关都是 `True` 且 RAG 成功时，旧关键词逻辑实际上不会执行。

#### 同步失败结果

统一形态：

```python
{
    "success": False,
    "sql": "SELECT ...",          # 输入校验或 LLM 失败时可能没有
    "error": "错误说明",
    "error_type": "security",
    "metadata": {...},
}
```

---

### 第 12 步：API 或 CLI 返回给用户

#### 同步 API

`api_service.py` 将内部元组行：

```python
[("2026-07", 123456.78)]
```

转换成 JSON 友好的字典行：

```python
[
    {
        "month": "2026-07",
        "revenue": 123456.78,
    }
]
```

最终响应：

```json
{
  "success": true,
  "question": "查询上个月的收入",
  "sql": "SELECT ...",
  "columns": ["month", "revenue"],
  "rows": [
    {"month": "2026-07", "revenue": 123456.78}
  ],
  "formatted": "...文本表格...",
  "metadata": {
    "row_count": 1,
    "duration_ms": 820.5
  }
}
```

#### SSE 流式 API

事件顺序：

```text
sql_chunk（0 到多次）
    → sql_done（1 次）
    → result（成功）或 error（失败）
```

事件格式：

```text
event: sql_chunk
data: {"content":"SELECT "}

event: sql_done
data: {"sql":"SELECT ..."}

event: result
data: {"columns":["month","revenue"],"rows":[{"month":"2026-07","revenue":123456.78}],"row_count":1,"metadata":{...}}
```

前端处理方式：

- `sql_chunk`：逐段追加 SQL，形成打字机效果。
- `sql_done`：保存并显示完整 SQL。
- `result`：根据 `columns` 和 `rows` 渲染 HTML 表格。
- `error`：显示错误类型和错误信息。

#### CLI

CLI 从 `main.py` 结果中读取：

```python
result["sql"]
result["formatted"]
```

直接打印到终端；失败时打印 `result["error"]`。

---

## 四、异常和回退链路

| 发生位置 | 场景 | 系统行为 |
|---|---|---|
| API Pydantic | 请求问题缺失或长度不合法 | HTTP 422，`request_validation` |
| `query_parser.py` | 空问题 | `success=False`，`validation`；同步 API 映射为 HTTP 400 |
| 指标 RAG | 异常或无命中 | 旧关键词开关开启时回退 `indicator_knowledge.py`，否则不注入指标 |
| Schema Linking | 异常或无召回 | 回退静态全量 `SCHEMA` |
| LLM | 模型调用失败 | `error_type="llm"`；同步 API 映射 HTTP 502，SSE 返回 `error` 事件 |
| SQL 安全 | 危险 SQL、非查询、多语句、销售角色缺区域 | `error_type="security"`；同步 API 映射 HTTP 403 |
| 数据库 | SQL 语法错误 | `database_sql_syntax`；同步 API 映射 HTTP 422 |
| 数据库 | 连接失败 | `database_connection_error`；同步 API 映射 HTTP 503 |
| 数据库 | 查询超时 | `database_query_timeout`；同步 API 映射 HTTP 504 |
| 数据库 | 其他执行错误 | `database_execution_error` 或通用 `database`；通常 HTTP 500 |
| SSE 已开始推送后 | 任意业务异常 | HTTP 流内发送 `event: error`，不能再更改 HTTP 状态码 |

同步 API 会先按照内部 `error_type` 选择 HTTP 状态码，然后抛出 `HTTPException`；当前统一 HTTP 异常处理器返回给客户端的响应体中，`error_type` 会变成 `"http_exception"`，原始细分类型主要体现在 HTTP 状态码上。SSE 不经过这次转换，流内 `error` 事件保留业务错误类型。

---

## 五、复杂分析 Agent 链路

Agent 用于“最近三个月利润为什么下降”这种需要多次查询和归纳的问题。

### Agent 第 1 步：QueryDecomposer 拆解问题

[query_decomposer.py](../query_decomposer.py) 把静态 `SCHEMA`、可用维度和 `indicators_full.json` 指标目录注入拆解 Prompt，要求 LLM 返回 JSON。

输出形态：

```python
{
    "question_type": "diagnosis",
    "analysis_goal": "定位最近三个月利润下降的主要原因",
    "subtasks": [
        {
            "task_id": "task_1",
            "task_name": "利润趋势",
            "task_type": "trend",
            "description": "查询最近三个月利润变化",
            "depends_on": [],
            "dimensions": ["月份"],
            "metrics": ["利润"],
        },
        {
            "task_id": "task_2",
            "task_name": "毛利变化",
            "task_type": "diagnosis",
            "description": "分析毛利变化对利润的影响",
            "depends_on": ["task_1"],
            "dimensions": ["月份"],
            "metrics": ["毛利"],
        },
    ],
}
```

示例内容用于说明结构，真实子任务由 LLM 生成。

拆解结果会校验：

- JSON/Pydantic 结构是否合法。
- `depends_on` 是否只引用前面任务。
- 维度是否在允许列表内。
- 子任务数量是否超过当前问题类型限制。
- 校验失败时带错误原因自动重试一次。

### Agent 第 2 步：PlanGenerator 生成可执行计划

`PlanGenerator` 把 `task_id` 转成顺序执行的 `step_id`，输出：

```python
{
    "original_question": "最近三个月利润为什么下降？",
    "question_type": "diagnosis",
    "analysis_goal": "定位最近三个月利润下降的主要原因",
    "steps": [
        {
            "step_id": "step_1",
            "task_id": "task_1",
            "step_name": "利润趋势",
            "action": "text2sql",
            "question": "请执行子任务：利润趋势。...",
            "depends_on": [],
            "metrics": ["利润"],
            "dimensions": ["月份"],
            "expected_output": "指标：利润；维度：月份",
        }
    ],
}
```

### Agent 第 3 步：StepExecutor 逐步调用 Text2SQL

每个步骤默认调用一次：

```python
ChatBISystem.run(
    user_question=步骤问题,
    use_schema_linking=True,
    use_indicator_rag=True,
    use_indicator_knowledge=True,
)
```

也就是说，每个 Agent 步骤内部仍然完整经过前文的指标检索、Prompt、LLM、安全和数据库链路。

如果当前步骤依赖前置步骤，执行器会把前置结果序列化成 JSON 并追加到本步骤问题：

```json
{
  "step_id": "step_1",
  "step_name": "利润趋势",
  "columns": ["month", "profit"],
  "rows": [{"month": "2026-07", "profit": 10000}],
  "result_reference": "memory://step_1"
}
```

`main.py` 返回的元组行会被标准化为字典行，形成 `StepExecutionResult`：

```python
{
    "step_id": "step_1",
    "task_id": "task_1",
    "step_name": "利润趋势",
    "success": True,
    "status": "completed",
    "attempts": 1,
    "question": "...",
    "depends_on": [],
    "context_used": "",
    "storage_backend": "memory",
    "result_reference": "memory://step_1",
    "sql": "SELECT ...",
    "columns": ["month", "profit"],
    "rows": [{"month": "2026-07", "profit": 10000}],
    "formatted": "...",
    "error": None,
}
```

### Agent 第 4 步：中间结果存储和失败策略

两种存储方式：

- `memory`：保存到进程内字典，引用为 `memory://step_1`。
- `temp_table`：保存到 MySQL 临时表，引用为 `temp_table://tmp_agent_step_1`。

失败处理：

- 每一步最多尝试 `1 + max_retries` 次。
- `failure_policy="abort"`：一步失败后，后续步骤全部标记 `skipped`。
- `failure_policy="skip"`：不依赖失败步骤的任务可以继续；依赖失败步骤的任务会跳过。

### Agent 第 5 步：ResultSummarizer 生成执行摘要

输出：

```python
{
    "original_question": "最近三个月利润为什么下降？",
    "analysis_goal": "定位最近三个月利润下降的主要原因",
    "completed_steps": 2,
    "failed_steps": 0,
    "skipped_steps": 0,
    "key_findings": [
        "利润趋势：month=2026-07，profit=10000",
        "毛利变化：month=2026-07，gross_profit=15000",
    ],
    "summary_text": "已完成 2 个步骤，失败 0 个步骤，跳过 0 个步骤。...",
}
```

### Agent 第 6 步：ReportGenerator 生成业务报告

[report_generator.py](../report_generator.py) 把原问题、分析目标、摘要和每一步前三行预览交给 LLM，要求返回结构化 JSON。

输出模型：

```python
{
    "title": "最近三个月利润为什么下降？",
    "executive_summary": "...",
    "key_findings": ["..."],
    "root_causes": ["..."],
    "trend_judgment": "...",
    "action_suggestions": ["..."],
    "markdown": "# 最近三个月利润为什么下降？\n...",
}
```

如果没有 LLM API Key、LLM 调用失败或返回 JSON 不合法，则使用确定性的模板报告兜底，保证 `report` 始终存在。

### Agent 最终返回

`PlanAndExecuteAgent.run()` 最终返回：

```python
{
    "original_question": "...",
    "decomposition": {...},
    "plan": {...},
    "step_results": [...],
    "summary": {...},
    "report": {...},
}
```

CLI 将这个完整字典序列化为 JSON 打印到终端。

---

## 六、不在在线主链路中的模块

这些文件属于项目的一部分，但不会在每次用户查询中自动执行：

| 模块 | 实际定位 |
|---|---|
| `schema_generator.py` | 离线读取 MySQL `information_schema` 并生成 Schema；不是查询时动态读取数据库结构 |
| `error_analyzer.py` | 对评测或收集到的 SQL 错误进行分类分析；主查询异常不会自动调用它 |
| `evaluator.py` | 使用 `test_cases.json` 批量评测 SQL 准确率 |
| `vector_search_demo.py` | 手写向量检索教学演示，不被生产主链路调用 |
| `text2sql_v0.py` / `v1.py` / `v2.py` | 历史教学版本，各自独立运行 |
| `indicator_knowledge.py` | 默认配置下是旧版主路径；开启指标 RAG 后变为可选关键词兜底 |

---

## 七、最容易混淆的几个数据概念

| 名称 | 类型 | 含义 |
|---|---|---|
| `user_question` | `str` | 用户原始自然语言问题 |
| `parsed` | `dict` | 当前只包含清洗后问题和是否合法 |
| `detected_indicators` | `list[str]` | 直接识别出的标准指标名，用于 metadata |
| `indicator_block` | `str` | 唯一一份指标知识文本，拼入 Prompt |
| `dynamic_schema` | `str` | Schema Linking 生成的表、字段和 Join 描述 |
| `system_msg` | `str` | LLM 系统角色消息 |
| `prompt` | `str` | Schema、规则、示例、指标知识和问题组成的完整提示词 |
| `sql` | `str` | LLM 生成并清理 Markdown 后的 SQL |
| `secured_sql` | `str` | 安全模块校验并可能追加权限过滤后的实际执行 SQL |
| `columns` | `list[str]` | 数据库结果列名 |
| `results` | `list[tuple]` | `main.py` 内部使用的数据库结果行 |
| `rows` | `list[dict]` | API、SSE 和 Agent 使用的 JSON 友好结果行 |
| `formatted` | `str` | CLI/同步接口使用的文本表格 |
| `metadata` | `dict` | 开关、模型、权限、数据源、耗时和慢查询信息 |

## 八、一句话记住整个项目

```text
ChatBI 先把“用户说了什么”补全成“模型理解 SQL 所需的数据库结构、指标口径和业务规则”，
再让 LLM 生成 SQL；SQL 经过权限与安全处理后执行，结果经过脱敏和格式转换，最后以 JSON、SSE 或终端文本返回用户。
```
