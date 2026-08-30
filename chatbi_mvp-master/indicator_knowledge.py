"""
指标知识模块

负责加载指标定义、识别用户问题中的指标关键词、
生成指标知识文本并注入 Prompt。

第9课实战：最简指标知识注入，为第18-19课完整知识库做铺垫。
"""

import json
from typing import Optional


class IndicatorKnowledge:
    """指标知识模块：加载指标定义、识别问题中的指标、生成指标知识文本"""

    def __init__(self, config_path: str = "indicators.json"):
        """
        读取指标 JSON，并在实例上建立两套查询映射。

        self.indicators 使用标准指标名作为 key，保存完整指标配置；self.alias_map
        把标准名称和别名统一映射到标准指标名。__init__ 按 Python 约定返回 None，
        真正的初始化结果保存在这两个实例属性中。

        返回结果与实例状态示例：
            ik = IndicatorKnowledge()
            # __init__ -> None

            list(ik.indicators)
            # -> ["收入", "销售成本", "毛利", "期间费用", "利润"]

            ik.alias_map["销售额"]
            # -> "收入"

            ik.alias_map["净利润"]
            # -> "利润"
        """
        # 第 1 步：读取 indicators.json，把 JSON 对象转换成 Python dict。
        # data 的结构示例（下面截取“收入”和“利润”两个真实指标）：
        # {
        #     "indicators": [
        #         {
        #             "name": "收入",
        #             "aliases": ["销售额", "营收", "销售收入"],
        #             "definition": "不含税销售收入，财务口径的销售额",
        #             "formula": "SUM(o.net_amount * r.rate_to_cny)",
        #             "data_source": "sales_orders o JOIN exchange_rates r ON o.order_date = r.rate_date AND o.currency = r.currency",
        #             "depends_on": [],
        #             "time_field": "o.order_date",
        #             "filters": ["o.order_status = 'completed'"],
        #         },
        #         {
        #             "name": "利润",
        #             "aliases": ["净利润", "经营利润", "profit"],
        #             "definition": "企业经营利润，等于毛利减去期间费用",
        #             "formula": "gross_profit - total_expense",
        #             "data_source": "需跨 sales_orders、dim_products、exchange_rates、finance_expenses",
        #             "depends_on": ["毛利", "期间费用"],
        #             "time_field": "o.order_date / expense_date",
        #             "filters": ["o.order_status = 'completed'"],
        #         },
        #     ]
        # }
        with open(config_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        # 第 2 步：把原来的指标列表改造成“标准指标名 -> 完整指标配置”的字典。
        # 字典推导式中，ind["name"] 是 key，整个 ind 字典是 value。
        # 构建完成后的结构示例：
        # {
        #     "收入": {
        #         "name": "收入",
        #         "aliases": ["销售额", "营收", "销售收入"],
        #         "definition": "不含税销售收入，财务口径的销售额",
        #         "formula": "SUM(o.net_amount * r.rate_to_cny)",
        #         ...
        #     },
        #     "销售成本": {...},
        #     "毛利": {...},
        #     "期间费用": {...},
        #     "利润": {...},
        # }
        # 因此 self.indicators["收入"] 可以直接取得“收入”的完整配置。
        self.indicators = {ind["name"]: ind for ind in data["indicators"]}

        # 第 3 步：构建“标准名称或别名 -> 标准指标名”的统一映射。
        self.alias_map = {}
        for ind in data["indicators"]:
            # 标准名称本身也必须能够匹配。
            # 例如："收入" -> "收入"；英文名称会先通过 lower() 转成小写。
            # 这里是把所有ind里面的name映射到alias这个字典里面去
            self.alias_map[ind["name"].lower()] = ind["name"]

            # ind.get("aliases", []) 表示：存在 aliases 就遍历它；不存在则使用空列表，
            # 从而避免因为某个指标没有 aliases 字段而抛出 KeyError。
            for alias in ind.get("aliases", []):
                # 例如：“销售额”“营收”“销售收入”最终都映射成标准名称“收入”。
                self.alias_map[alias.lower()] = ind["name"]

        # 循环结束后，当前 indicators.json 对应的 alias_map 实际形态如下：
        # {
        #     "收入": "收入",
        #     "销售额": "收入",
        #     "营收": "收入",
        #     "销售收入": "收入",
        #     "销售成本": "销售成本",
        #     "成本": "销售成本",
        #     "毛利": "毛利",
        #     "毛利润": "毛利",
        #     "gross_profit": "毛利",
        #     "期间费用": "期间费用",
        #     "费用": "期间费用",
        #     "总费用": "期间费用",
        #     "利润": "利润",
        #     "净利润": "利润",
        #     "经营利润": "利润",
        #     "profit": "利润",
        # }
        # 后续 detect_indicators() 就会遍历这个字典，在用户问题中寻找这些 key。

    def detect_indicators(self, question: str) -> list[str]:
        """
        使用字符串包含匹配，在用户问题中查找标准指标名或别名。

        匹配前会把问题和英文别名转为小写；同一指标被多个别名命中时只保留
        一次。返回值始终是 list[str]，没有命中时返回空列表。

        返回结果示例：
            ik.detect_indicators("查询销售额和销售成本")
            # -> ["收入", "销售成本"]

            ik.detect_indicators("查询最近新增的客户数量")
            # -> []
        """
        detected = []
        question_lower = question.lower()
        for alias, standard_name in self.alias_map.items():
            if alias in question_lower and standard_name not in detected:
                detected.append(standard_name)
        return detected

    def get_indicator_text(self, indicator_name: str) -> str:
        """
        根据标准指标名读取配置，并格式化为一段可注入 Prompt 的字符串。

        基础内容包括名称、定义、计算公式和数据来源；depends_on 或 filters
        非空时才追加对应行。返回值始终是 str，指标不存在时返回空字符串。

        返回结果示例：
            ik.get_indicator_text("收入")
            # -> '''指标：收入
            #       定义：不含税销售收入，财务口径的销售额
            #       计算公式：SUM(o.net_amount * r.rate_to_cny)
            #       数据来源：sales_orders o JOIN exchange_rates r ON o.order_date = r.rate_date AND o.currency = r.currency
            #       强制过滤：o.order_status = 'completed'
            #     '''

           "\n".join(列表)：把列表里面所有字符串，用换行符 \n拼接，变成一个完整大字符串     

            ik.get_indicator_text("不存在的指标")
            # -> ""
        """
        ind = self.indicators.get(indicator_name)
        if not ind:
            return ""

        lines = [
            f"指标：{ind['name']}",
            f"  定义：{ind['definition']}",
            f"  计算公式：{ind['formula']}",
            f"  数据来源：{ind['data_source']}",
        ]
        if ind.get("depends_on"):
            lines.append(f"  依赖指标：{', '.join(ind['depends_on'])}")
        if ind.get("filters"):
            lines.append(f"  强制过滤：{' AND '.join(ind['filters'])}")
        return "\n".join(lines)

    def build_knowledge_block(self, question: str) -> str:
        """
        接收用户问题，先识别标准指标，再生成完整的指标知识字符串。

        这段代码是多余代码，用于最下面自测用的不用管

        返回结果示例：
            ik.build_knowledge_block("查询收入")
            # -> '''【指标知识】
            #
            #     指标：收入
            #       定义：不含税销售收入，财务口径的销售额
            #       计算公式：SUM(o.net_amount * r.rate_to_cny)
            #       数据来源：sales_orders o JOIN exchange_rates r ON o.order_date = r.rate_date AND o.currency = r.currency
            #       强制过滤：o.order_status = 'completed'
            #     '''

            ik.build_knowledge_block("查询最近新增的客户数量")
            # -> ""
        """
        detected = self.detect_indicators(question)
        return self.build_knowledge_block_from_detected(detected)

    def build_knowledge_block_from_detected(self, detected: list[str]) -> str:
        """
        根据已经识别出的标准指标名列表生成指标知识字符串。

        该方法不会再次扫描用户问题。它会为命中指标追加直接依赖指标，并通过
        injected 集合避免重复注入。当前只展开一层依赖：例如“利润”会追加
        “毛利”和“期间费用”，但不会继续把“毛利”的依赖展开为独立指标块。

        返回值始终是 str；传入空列表时返回空字符串。

        返回结果示例：
            ik.build_knowledge_block_from_detected(["利润"])
            # -> '''【指标知识】
            #
            #     指标：利润
            #       定义：企业经营利润，等于毛利减去期间费用
            #       计算公式：gross_profit - total_expense
            #       数据来源：需跨 sales_orders、dim_products、exchange_rates、finance_expenses
            #       依赖指标：毛利, 期间费用
            #       强制过滤：o.order_status = 'completed'
            #
            #     指标：毛利
            #       定义：销售收入减去销售成本
            #       计算公式：revenue - cost
            #       数据来源：需同时关联 sales_orders、dim_products、exchange_rates
            #       依赖指标：收入, 销售成本
            #       强制过滤：o.order_status = 'completed'
            #
            #     指标：期间费用
            #       定义：企业日常经营发生的费用，包括研发、销售、管理、财务四大费用
            #       计算公式：SUM(rd_expense + selling_expense + admin_expense + finance_expense)
            #       数据来源：finance_expenses
            #     '''

            ik.build_knowledge_block_from_detected([])
            # -> ""
        """
        if not detected:
            return ""

        blocks = ["【指标知识】"]
        injected = set()
        for name in detected:
            if name not in injected:
                blocks.append(self.get_indicator_text(name))
                injected.add(name)
            # 注入依赖指标
            ind = self.indicators.get(name)
            if ind and ind.get("depends_on"):
                for dep in ind["depends_on"]:
                    if dep not in injected:
                        blocks.append(self.get_indicator_text(dep))
                        injected.add(dep)
        return "\n\n".join(blocks)

    def get_indicator_context(self, question: str) -> dict[str, list[str] | str]:
        """
        一次关键词扫描同时生成标准指标列表和 Prompt 指标知识块。

        返回值是包含两个固定字段的 dict：detected_indicators 是直接从问题中
        命中的 list[str]，不包含因 depends_on 追加的指标；indicator_block 是
        包含直接命中指标及其一层依赖的 str。

        返回结果示例：
            ik.get_indicator_context("查询上个月的利润")
            # -> {
            #     "detected_indicators": ["利润"],
            #     "indicator_block": '''【指标知识】
            #
            #         指标：利润
            #           定义：企业经营利润，等于毛利减去期间费用
            #           计算公式：gross_profit - total_expense
            #           数据来源：需跨 sales_orders、dim_products、exchange_rates、finance_expenses
            #           依赖指标：毛利, 期间费用
            #           强制过滤：o.order_status = 'completed'
            #
            #         指标：毛利
            #           定义：销售收入减去销售成本
            #           计算公式：revenue - cost
            #           数据来源：需同时关联 sales_orders、dim_products、exchange_rates
            #           依赖指标：收入, 销售成本
            #           强制过滤：o.order_status = 'completed'
            #
            #         指标：期间费用
            #           定义：企业日常经营发生的费用，包括研发、销售、管理、财务四大费用
            #           计算公式：SUM(rd_expense + selling_expense + admin_expense + finance_expense)
            #           数据来源：finance_expenses
            #         '''
            # }

        该字典最终返回给 main.py：detected_indicators 写入响应 metadata，
        indicator_block 传给 build_prompt(indicator_knowledge=indicator_block)。
        """
        detected = self.detect_indicators(question)
        return {
            "detected_indicators": detected,
            "indicator_block": self.build_knowledge_block_from_detected(detected),
        }


if __name__ == "__main__":
    # 自测：验证指标识别与知识块生成
    ik = IndicatorKnowledge()

    test_questions = [
        "查询上个月的利润",
        "按产品线统计毛利率",
        "查询已完成订单的总数量",
    ]

    for q in test_questions:
        print(f"\n问题：{q}")
        detected = ik.detect_indicators(q)
        print(f"识别到的指标：{detected}")
        block = ik.build_knowledge_block(q)
        if block:
            print("生成的知识块：")
            print(block)
        else:
            print("未识别到指标")
