# ChatBI 项目理解 FAQ

> 用于持续记录阅读 ChatBI 项目时遇到的问题、代码中的真实行为和理解结论。
> 本文只解释当前代码，不代表已经修改实现。

## FAQ 001：启用指标 RAG 后，Prompt 还会拼接旧版关键词匹配的指标吗？

### 问题

`indicator_knowledge.py` 是早期版本：检查用户自然语言问题是否包含指标名称或别名，再把命中的指标映射为标准指标。

后来项目新增了 `indicator_retriever.py`，通过向量检索实现指标 RAG。那么启用指标 RAG 后，Prompt 拼接的是不是只包含 RAG 检索到的指标，旧版关键词匹配就不再使用了？

### 简短答案

**是，但需要补充一个“兜底”条件。**

- 指标 RAG 成功检索到指标时，Prompt **只拼接 RAG 生成的指标知识块**。
- 此时不会再执行旧版关键词匹配，也不会把两套指标结果合并或重复拼接。
- 如果 RAG 抛出异常，或者检索结果为空，且 `use_indicator_knowledge=True`，系统才会调用 `indicator_knowledge.py` 做关键词匹配兜底。
- 如果 `use_indicator_knowledge=False`，RAG 失败或无结果时不会进行关键词兜底，Prompt 中也不会注入指标知识。

因此，当前设计准确地说是：

```text
指标 RAG 优先 → RAG 无结果或异常时可回退关键词匹配 → 最终只拼接一个指标知识块
```

### 当前代码是怎样执行的？

指标选择逻辑集中在 `main.py` 的 `ChatBISystem._resolve_indicator_context()` 中。

```text
用户问题
    ↓
use_indicator_rag 是否为 True？
    ├── 是：调用 indicator_retriever.retrieve_indicator_context()
    │       ├── RAG 返回非空 indicator_block：直接使用 RAG 结果
    │       └── RAG 返回空结果或发生异常：
    │               ├── use_indicator_knowledge=True：使用旧版关键词匹配兜底
    │               └── use_indicator_knowledge=False：不注入指标知识
    │
    └── 否：
            ├── use_indicator_knowledge=True：使用旧版关键词匹配
            └── use_indicator_knowledge=False：不注入指标知识
```

对应的开关组合如下：

| `use_indicator_rag` | `use_indicator_knowledge` | 实际行为 |
|---|---|---|
| `False` | `False` | 不检索、不注入指标知识 |
| `False` | `True` | 只使用 `indicator_knowledge.py` 关键词匹配 |
| `True` | `False` | 只使用指标 RAG；RAG 为空或异常时不兜底 |
| `True` | `True` | RAG 优先；RAG 为空或异常时使用关键词匹配兜底 |

### Prompt 最终拼接了什么？

无论走 RAG 还是关键词匹配，`_resolve_indicator_context()` 最终只返回一份：

```python
(detected_indicators, indicator_block)
```

`main.py` 再把这一个 `indicator_block` 传给 `prompt_builder.build_prompt()` 的 `indicator_knowledge` 参数。

`prompt_builder.py` 不关心知识块来自关键词匹配还是 RAG，只判断它是否非空：

```python
if indicator_knowledge:
    prompt += indicator_knowledge
```

所以 Prompt 中只有一个 `【指标知识】` 区块，不会同时拼接“旧版关键词指标块 + RAG 指标块”。

### 两套指标知识块有什么差别？

| 对比项 | 旧版关键词匹配 | 指标 RAG |
|---|---|---|
| 实现文件 | `indicator_knowledge.py` | `indicator_retriever.py` |
| 数据来源 | `indicators.json` | `indicators_full.json` |
| 匹配方式 | 指标名称/别名是否直接出现在问题中 | Embedding 向量语义相似度检索 |
| 表达能力 | 必须出现已配置关键词或别名 | 可以识别“赚了多少”等没有直接指标名的表达 |
| 依赖指标 | 根据 `depends_on` 注入 | 根据 `depends_on` 展开，并标记为依赖指标 |
| Prompt 内容 | 定义、公式、数据来源、强制过滤等 | 定义、公式、数据来源、注意事项、SQL 参考等 |

### 当前默认配置需要注意什么？

`config.py` 当前默认值是：

```text
indicator_knowledge = True
indicator_rag       = False
```

因此，如果没有通过环境变量、API 请求参数或方法参数覆盖开关，系统默认仍然走旧版关键词匹配。

如果只把 `use_indicator_rag` 打开，而保持 `use_indicator_knowledge=True`，实际效果是：

```text
RAG 为主，关键词匹配为兜底
```

如果希望完全不再调用旧版关键词匹配，应使用：

```text
use_indicator_rag=True
use_indicator_knowledge=False
```

这种配置的代价是：RAG 服务异常、索引不可用或相似度低于阈值时，Prompt 不会获得任何指标知识。

### 应该怎样理解这两个开关？

从当前代码的真实语义来看：

- `use_indicator_rag`：是否把向量检索作为主要指标识别方式。
- `use_indicator_knowledge`：是否启用旧版关键词识别；当 RAG 已开启时，它同时决定是否允许关键词兜底。

所以 `use_indicator_knowledge` 这个名字容易被理解成“是否注入任何指标知识”，但在当前主链路中，它实际上控制的是**旧版关键词路径及其兜底能力**。

### 推荐的理解和使用方式

在不修改代码的前提下，通常可以保留下面的组合：

```text
use_indicator_rag=True
use_indicator_knowledge=True
```

这样正常情况下只使用 RAG 检索结果；只有 RAG 无结果或异常时才走旧关键词逻辑，Prompt 仍然只会拼接一套指标知识。这兼顾了语义检索能力和运行稳定性。

如果你的目标是验证纯 RAG 效果，或者明确不希望旧版逻辑影响实验结果，再临时设置：

```text
use_indicator_rag=True
use_indicator_knowledge=False
```

### 相关源码位置

- `main.py:72`：`_resolve_indicator_context()`，决定使用 RAG、关键词匹配还是兜底。
- `main.py:162`：同步查询链路解析指标上下文。
- `main.py:170`：把唯一的 `indicator_block` 交给 `build_prompt()`。
- `main.py:360`：流式查询链路使用相同的指标选择逻辑。
- `prompt_builder.py:124`：`build_prompt()` 接收指标知识块。
- `prompt_builder.py:182`：非空时把指标知识块追加到 Prompt。
- `indicator_knowledge.py:14`：旧版关键词匹配实现。
- `indicator_retriever.py:125`：指标向量检索及阈值过滤。
- `indicator_retriever.py:238`：一次检索同时生成命中列表和 Prompt 知识块。
- `config.py:55`：指标知识与指标 RAG 的默认功能开关。

