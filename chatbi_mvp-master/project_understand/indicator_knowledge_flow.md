# IndicatorKnowledge 规则映射与 Prompt 注入链路

> 本文只分析旧版 `indicator_knowledge.py` 的规则映射路径，不讨论指标 RAG、Schema Linking、SQL 执行或 Agent。

## 一、这条路径什么时候执行？

需要满足：

```python
use_indicator_knowledge = True
use_indicator_rag = False
```

[config.py](../config.py) 当前默认配置正是：

```python
"indicator_knowledge": True,
"indicator_rag": False,
```

因此，如果 API、CLI 或环境变量没有覆盖开关，系统默认使用旧版关键词规则映射。

## 二、完整调用链

```mermaid
flowchart LR
    U[用户自然语言问题] --> M[main.py ChatBISystem.run]
    M --> R[resolve_indicator_context]
    R --> C[get_indicator_context]
    C --> D[detect_indicators]
    D --> B[build_knowledge_block_from_detected]
    B --> T[get_indicator_text]
    T --> C
    C --> R
    R --> P[prompt_builder.py build_prompt]
    P --> L[llm_client.py]
```

用一句话表示：

```text
用户问题
  → main.py 选择旧版指标路径
  → indicator_knowledge.py 查找名称和别名
  → 映射为标准指标名
  → 从 indicators.json 读取指标定义
  → 生成 indicator_block
  → prompt_builder.py 拼入 Prompt
  → 交给 LLM 生成 SQL
```

下面用这个问题走完整流程：

```text
查询上个月的销售额
```

---

## 三、第 1 步：系统启动时加载指标配置

[runtime_factory.py](../runtime_factory.py) 构造运行组件时会创建：

```python
IndicatorKnowledge()
```

对应调用 [indicator_knowledge.py](../indicator_knowledge.py) 的：

```python
def __init__(self, config_path: str = "indicators.json"):
```

该方法读取 [indicators.json](../indicators.json)，并生成两套映射。

### 1. 标准指标映射

```python
self.indicators = {
    "收入": {
        "name": "收入",
        "aliases": ["销售额", "营收", "销售收入"],
        "definition": "不含税销售收入，财务口径的销售额",
        "formula": "SUM(o.net_amount * r.rate_to_cny)",
        "data_source": "...",
        "depends_on": [],
        "filters": ["o.order_status = 'completed'"],
    },
    "销售成本": {...},
    "毛利": {...},
    "期间费用": {...},
    "利润": {...},
}
```

用途：根据标准指标名找到完整指标配置。

```python
self.indicators["收入"]
# -> {"name": "收入", "formula": "SUM(...)" ...}
```

### 2. 别名映射

```python
self.alias_map = {
    "收入": "收入",
    "销售额": "收入",
    "营收": "收入",
    "销售收入": "收入",

    "成本": "销售成本",
    "销售成本": "销售成本",

    "毛利": "毛利",
    "毛利润": "毛利",
    "gross_profit": "毛利",

    "利润": "利润",
    "净利润": "利润",
    "经营利润": "利润",
    "profit": "利润",
}
```

用途：把用户可能使用的不同表达统一映射成标准指标名。

```python
self.alias_map["销售额"]
# -> "收入"

self.alias_map["净利润"]
# -> "利润"
```

---

## 四、第 2 步：用户问题进入 main.py

同步查询进入：

```python
ChatBISystem.run(
    user_question="查询上个月的销售额",
)
```

`main.py` 解析完功能开关后调用：

```python
detected_indicators, indicator_block = self._resolve_indicator_context(
    user_question=user_question,
    use_indicator_knowledge=use_indicator_knowledge,
    use_indicator_rag=use_indicator_rag,
    indicator_knowledge=runtime.indicator_knowledge,
)
```

此时：

```python
use_indicator_knowledge = True
use_indicator_rag = False
```

---

## 五、第 3 步：main.py 选择旧版关键词路径

`_resolve_indicator_context()` 的相关分支是：

```python
elif use_indicator_knowledge:
    context = indicator_knowledge.get_indicator_context(user_question)
    detected_indicators = context["detected_indicators"]
    indicator_block = context["indicator_block"]
```

因为没有开启 RAG，所以不会调用 `indicator_retriever.py`，而是直接调用：

```python
IndicatorKnowledge.get_indicator_context(
    "查询上个月的销售额"
)
```

---

## 六、第 4 步：get_indicator_context() 统一组织结果

[get_indicator_context()](../indicator_knowledge.py) 做两件事：

```python
def get_indicator_context(self, question: str):
    detected = self.detect_indicators(question)

    return {
        "detected_indicators": detected,
        "indicator_block": self.build_knowledge_block_from_detected(detected),
    }
```

对应流程：

```text
用户问题
  → detect_indicators() 找出标准指标名
  → build_knowledge_block_from_detected() 生成指标知识字符串
  → 返回包含两项内容的 dict
```

---

## 七、第 5 步：detect_indicators() 进行规则匹配

核心代码逻辑：

```python
question_lower = question.lower()

for alias, standard_name in self.alias_map.items():
    if alias in question_lower and standard_name not in detected:
        detected.append(standard_name)
```

用户问题：

```text
查询上个月的销售额
```

遍历到下面这组映射时：

```python
alias = "销售额"
standard_name = "收入"
```

执行字符串包含判断：

```python
"销售额" in "查询上个月的销售额"
# -> True
```

于是将标准指标名加入列表：

```python
detected = ["收入"]
```

最终返回：

```python
["收入"]
```

这一步没有使用：

- Embedding；
- 向量数据库；
- 语义相似度；
- LLM。

它只是普通的 Python 字符串包含判断。

---

## 八、第 6 步：生成指标知识块

`get_indicator_context()` 得到：

```python
detected = ["收入"]
```

然后调用：

```python
self.build_knowledge_block_from_detected(["收入"])
```

这个方法首先创建标题：

```python
blocks = ["【指标知识】"]
```

随后对每个标准指标调用：

```python
self.get_indicator_text("收入")
```

---

## 九、第 7 步：get_indicator_text() 格式化指标定义

方法从下面的位置获取配置：

```python
self.indicators["收入"]
```

然后生成字符串：

```python
'''指标：收入
  定义：不含税销售收入，财务口径的销售额
  计算公式：SUM(o.net_amount * r.rate_to_cny)
  数据来源：sales_orders o JOIN exchange_rates r ON o.order_date = r.rate_date AND o.currency = r.currency
  强制过滤：o.order_status = 'completed' '''
```

`build_knowledge_block_from_detected()` 再将标题和指标文本拼接起来：

```python
'''【指标知识】

指标：收入
  定义：不含税销售收入，财务口径的销售额
  计算公式：SUM(o.net_amount * r.rate_to_cny)
  数据来源：sales_orders o JOIN exchange_rates r ON o.order_date = r.rate_date AND o.currency = r.currency
  强制过滤：o.order_status = 'completed' '''
```

这个字符串就是：

```python
indicator_block
```

---

## 十、第 8 步：返回给 main.py

`get_indicator_context()` 最终返回：

```python
{
    "detected_indicators": ["收入"],
    "indicator_block": '''【指标知识】

指标：收入
  定义：不含税销售收入，财务口径的销售额
  计算公式：SUM(o.net_amount * r.rate_to_cny)
  数据来源：sales_orders o JOIN exchange_rates r ON o.order_date = r.rate_date AND o.currency = r.currency
  强制过滤：o.order_status = 'completed' ''',
}
```

`main.py` 将它拆成两个变量：

```python
detected_indicators = ["收入"]

indicator_block = '''【指标知识】

指标：收入
  定义：不含税销售收入，财务口径的销售额
  计算公式：SUM(o.net_amount * r.rate_to_cny)
  数据来源：sales_orders o JOIN exchange_rates r ON o.order_date = r.rate_date AND o.currency = r.currency
  强制过滤：o.order_status = 'completed' '''
```

两个变量用途不同：

| 变量 | 类型 | 用途 |
|---|---|---|
| `detected_indicators` | `list[str]` | 写入最终响应 `metadata`，用于观察直接命中了哪些指标 |
| `indicator_block` | `str` | 真正传给 `prompt_builder.py` 并拼入 Prompt |

---

## 十一、第 9 步：main.py 把知识块交给 Prompt 构造器

`main.py` 调用：

```python
system_msg, prompt = build_prompt(
    user_question,
    use_few_shot=use_few_shot,
    use_rules=use_rules,
    use_guards=use_guards,
    indicator_knowledge=indicator_block,
    use_schema_linking=use_schema_linking,
)
```

需要注意：

```python
indicator_knowledge=indicator_block
```

这里传入的是已经生成好的 `str`，不是 `IndicatorKnowledge` 对象。

---

## 十二、第 10 步：prompt_builder.py 拼入 Prompt

[prompt_builder.py](../prompt_builder.py) 判断指标知识字符串是否非空：

```python
if indicator_knowledge:
    prompt += f"""
{indicator_knowledge}
"""
```

非空时，最终 Prompt 的相关结构是：

```text
【数据库Schema】
...

【关键业务规则】
...

【示例】
...

【常见错误防护】
...

【指标知识】

指标：收入
  定义：不含税销售收入，财务口径的销售额
  计算公式：SUM(o.net_amount * r.rate_to_cny)
  数据来源：sales_orders o JOIN exchange_rates r ...
  强制过滤：o.order_status = 'completed'

【用户问题】
查询上个月的销售额

【要求】
1. 只输出 SQL 语句
2. 使用标准 MySQL 语法
...
```

之后完整的 `system_msg + prompt` 才交给 `llm_client.py` 生成 SQL。

---

## 十三、没有匹配到指标时

例如：

```text
查询最近新增的客户数量
```

如果问题中没有出现 `indicators.json` 配置的指标名或别名：

```python
detect_indicators(...)
# -> []
```

继续生成知识块：

```python
build_knowledge_block_from_detected([])
# -> ""
```

最终返回：

```python
{
    "detected_indicators": [],
    "indicator_block": "",
}
```

传给 `build_prompt()` 后：

```python
if indicator_knowledge:
```

判断结果为 `False`，因此 Prompt 中不会出现 `【指标知识】` 区块。

---

## 十四、依赖指标如何处理？

例如用户问题：

```text
查询上个月的利润
```

直接匹配结果：

```python
detected_indicators = ["利润"]
```

而“利润”在 `indicators.json` 中配置了：

```python
"depends_on": ["毛利", "期间费用"]
```

所以最终知识块包含：

```text
【指标知识】

指标：利润
...

指标：毛利
...

指标：期间费用
...
```

但是：

```python
detected_indicators
# -> ["利润"]
```

“毛利”和“期间费用”是依赖扩展出来的，不是用户问题直接命中的，因此不会加入 `detected_indicators`。

当前只展开一层依赖：

```text
利润
├── 毛利
└── 期间费用
```

虽然“毛利”又依赖“收入”和“销售成本”，当前代码不会继续把它们生成独立指标块。

---

## 十五、这套规则映射的特点和限制

### 优点

- 实现简单，不需要网络和向量数据库。
- 结果确定，同一个问题会得到相同匹配结果。
- 指标口径直接来自 `indicators.json`，容易维护和检查。
- 可以通过 aliases 支持常见业务叫法。

### 限制

- 只能识别配置过的指标名和别名。
- 不理解真正的自然语言语义。
- “公司最近赚了多少钱”不包含“利润”等已配置词时，可能无法命中。
- 使用子字符串包含判断，存在包含关系导致的多指标命中风险。
- 依赖指标目前只展开一层。

---

## 十六、一句话记住这条链路

```text
indicator_knowledge.py 使用 alias in question 做关键词包含匹配，
把用户表达映射成标准指标名，再从 indicators.json 读取定义、公式、数据来源和过滤条件，
生成一个 indicator_block 字符串，最后由 prompt_builder.py 放到用户问题之前一起发送给 LLM。
```
