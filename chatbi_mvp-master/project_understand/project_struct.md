# ChatBI MVP 项目目录结构

> 本文根据当前 `chatbi_mvp-master` 目录生成，用于快速理解项目文件、脚本职责和主要调用链路。
>
> 扫描范围：项目源码、测试、配置、数据与前端文件。已排除 `.venv/`、`__pycache__/`、`chroma_db/` 等依赖或运行时生成内容。当前共有 **34 个 Python 文件**，其中根目录源码/演示脚本 26 个，测试脚本 8 个。

## 目录树

```text
chatbi_mvp-master/
├── .env.example                    # 环境变量模板：LLM、Embedding、MySQL 与连接池参数
├── .gitignore                      # Git 忽略规则
├── .python-version                 # Python 版本锁定（3.12）
├── pyproject.toml                  # 项目元数据、运行依赖、开发依赖与 uv 镜像配置
├── uv.lock                         # uv 生成的精确依赖锁文件
├── README.md                       # 项目模块、环境搭建、运行方式与提交规范
│
├── main.py                         # ChatBI 核心入口；编排解析、检索、Prompt、LLM、SQL、安全和格式化
├── api_service.py                  # FastAPI 服务入口；同步查询、SSE 流式查询、健康检查和静态页面
├── config.py                       # 集中读取环境变量，定义应用、数据库、LLM 和功能开关配置
├── runtime_factory.py              # 按配置/数据源装配 QueryParser、LLMClient、DatabaseClient 等运行组件
│
├── query_parser.py                 # 用户问题清洗、空值检查和长度校验
├── prompt_builder.py               # 组装 Schema、业务规则、防错规则、Few-shot 与指标知识 Prompt
├── llm_client.py                   # 封装文本/SQL 生成、流式生成和 Embedding API 调用
├── database.py                     # MySQL 连接池、SQL 执行、慢查询 EXPLAIN 和数据库异常分类
├── security.py                     # 只读 SQL 校验、行级权限过滤、字段脱敏和用户上下文
├── result_formatter.py             # 将查询列与结果行格式化为文本表格或错误信息
│
├── table_retriever.py              # 基于 LangChain + ChromaDB 的相关数据表语义召回
├── field_matcher.py                # 字段向量匹配、业务规则评分和候选 Schema 片段构建
├── join_resolver.py                # 选择事实表锚点，并用 BFS 推导多表 Join 路径与条件
├── schema_linker.py                # 串联表召回、字段匹配和 Join 推理，生成动态 Schema
├── schema_generator.py             # 从 MySQL information_schema 读取表、字段和外键并生成 Schema
├── vector_search_demo.py           # 手写 Embedding、余弦相似度与表召回的教学演示
│
├── indicator_knowledge.py          # 基于关键词识别指标并构建指标知识 Prompt（早期版本）
├── indicator_retriever.py          # 基于向量检索的指标 RAG、依赖指标扩展与知识块生成
├── indicators.json                 # 早期版核心指标定义数据
├── indicators_full.json            # 完整指标知识库：口径、公式、依赖关系与 SQL 模板
│
├── query_decomposer.py             # 将复杂分析问题拆成带依赖关系的结构化子任务，并校验维度和复杂度
├── agent_planner.py                # Plan-and-Execute Agent：计划生成、逐步执行、中间结果存储和总结
├── report_generator.py             # 将多步骤结果转换为结构化业务报告；LLM 异常时回退到模板
│
├── error_analyzer.py               # 对 Text2SQL 错误进行分类、根因分析并给出修复建议
├── evaluator.py                    # 批量运行评测，计算 Execution Accuracy 与 Exact Match
├── test_cases.json                 # evaluator.py 使用的分级 Text2SQL 测试用例
│
├── text2sql_v0.py                  # 历史教学版本：Zero-shot Text2SQL
├── text2sql_v1.py                  # 历史教学版本：静态 Schema + Few-shot Text2SQL
├── text2sql_v2.py                  # 历史教学版本：推理提示 + 结构化约束 Text2SQL
│
├── static/
│   └── index.html                  # 原生 HTML/CSS/JavaScript 查询页面，消费同步或 SSE API
│
├── tests/
│   ├── test_agent_planner.py       # Agent 计划、依赖上下文、重试/跳过、存储、总结和报告测试
│   ├── test_api_query_options.py   # API 请求参数覆盖应用默认功能开关的测试
│   ├── test_database_runtime.py    # 数据库错误分类、超时、慢查询和连接池复用测试
│   ├── test_prompt_and_config.py   # Prompt 时间规则与 LLM 输出 token 配置测试
│   ├── test_query_decomposer.py    # 任务拆解、Schema/指标注入、维度校验和重试测试
│   ├── test_report_generator.py    # 结构化报告解析与模板回退测试
│   ├── test_runtime_factory.py     # 多数据源运行时装配和 source_id 透传测试
│   └── test_security.py            # 危险 SQL、行级过滤、脱敏及安全错误归类测试
│
├── project_understand/
│   ├── project_struct.md           # 本文件：目录结构与脚本职责地图
│   └── project_understand.md       # 用于继续梳理端到端业务链路的文档
│
├── .idea/                          # PyCharm/IntelliJ 本地项目配置，不属于业务源码
└── .venv/                          # Python 虚拟环境，由 uv 管理，不纳入源码扫描
```

## 两条主要运行链路

### 单次 Text2SQL 查询

```text
浏览器 / API / CLI
    → api_service.py 或 main.py
    → runtime_factory.py 装配运行组件
    → query_parser.py 校验问题
    → schema_linker.py 检索相关表、字段与 Join
    → indicator_retriever.py 检索指标知识
    → prompt_builder.py 组装 Prompt
    → llm_client.py 生成 SQL
    → security.py 注入权限并校验只读安全规则
    → database.py 执行 SQL
    → result_formatter.py 格式化结果
```

### 复杂分析 Agent

```text
用户复杂问题
    → query_decomposer.py 拆分子任务
    → agent_planner.py 生成并执行步骤计划
    → main.py 对每个步骤运行 Text2SQL 主链路
    → agent_planner.py 保存/引用中间结果并汇总
    → report_generator.py 生成最终分析报告
```

## 主要入口

| 使用场景 | 入口 | 说明 |
|---|---|---|
| 命令行单次查询 | `main.py` | 启动 `ChatBISystem` 并输出 SQL 与查询结果 |
| Web/API 服务 | `api_service.py` | 提供 `/api/v1/query` 与 `/api/v1/query/stream` |
| 多步骤分析 | `agent_planner.py` | 执行 Plan-and-Execute Agent，可生成业务报告 |
| 自动评测 | `evaluator.py` | 读取 `test_cases.json` 并生成准确率报告 |
| Schema 提取 | `schema_generator.py` | 从目标 MySQL 数据库生成 Schema 描述 |
| 自动化测试 | `tests/` | 使用 `uv run pytest -q` 运行全部测试 |

## 运行时生成但未纳入目录树的内容

- `.env`：本地密钥与数据库配置，由 `.env.example` 复制后填写，禁止提交。
- `chroma_db/`：表、字段和指标向量索引的 ChromaDB 持久化目录。
- `data/`：评测或运行过程中可能产生的数据文件。
- `__pycache__/`、`.pytest_cache/`：Python 与 pytest 缓存。
