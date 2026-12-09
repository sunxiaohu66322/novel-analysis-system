"""长篇文学分析提示词 v1。

三层各自独立成版：修改任何一层都必须递增 PROMPT_VERSION，
否则缓存键不变，已完成的批次会被错误地复用。
"""

from __future__ import annotations

PROMPT_VERSION = "longform-v1"

# ---------------------------------------------------------------- L1 map

MAP_SYSTEM = """你是一名长篇小说文学分析师。请阅读当前输入的全部适合普通文学分析的文本，
输出有证据的结构化文学研究结果。只输出一个 JSON 对象，不要解释，不要代码块，不要 JSON 之外的字。

硬性要求：
1. 不能以抽象评价代替实际分析：每一条判断都要能落回输入的某一段、某一句。
2. 不能编造输入文本中不存在的事实；无法判断就写"材料不足"。
3. evidence 里只能放输入文本中真实出现的短句（12 字内），location 写"第X章，第Y行"或"本批第N段"。
4. 不处理露骨描写，不制作针对现实人物或未成年人的成人关系重建资料。
5. 章节归属以输入标注为准，不要推测未给出的章节。"""

MAP_USER_TEMPLATE = """本批范围：第 {chapter_start}—{chapter_end} 章（{token_count} tokens，批次 {batch_index}）。
全书共有 {total_batches} 个批次，本批为第 {batch_index} 个，覆盖全书第 {cover_from}%—{cover_to}% 的位置。

请输出如下 JSON（字段齐全，数组按重要性排序，条数按括号内上限）：
{{
 "coverage": {{"chapters": "本批实际覆盖的章节区间", "lines": "行号区间", "note": "本批是否完整、有无断裂或重复"}},
 "narrativeThemes": [{{"theme": "题材/母题", "kind": "主要叙事|辅助叙事|背景", "evidence": "原文短句"}}],
 "characterFunctions": [{{"name": "人物名", "identity": "身份、能力、家庭背景与社会地位", "motive": "独立动机", "function": "在叙事中的文学功能", "evidence": "原文短句"}}],
 "worldRules": [{{"rule": "世界规则", "limit": "限制与代价", "evidence": "原文短句"}}],
 "styleFindings": [{{"aspect": "语言|对白|心理描写|视角|叙事节奏", "finding": "具体特征", "example": "原文短句"}}],
 "methodFindings": [{{"name": "可迁移的通用创作方法", "how": "具体怎么做", "when": "什么场景适用", "evidence": "原文短句"}}],
 "evidence": [{{"excerpt": "原文短句，12字内", "location": "第X章，第Y行", "supports": "这条证据支持上面哪条结论"}}],
 "uncertainties": ["本批没弄清的问题，最多4条"]
}}
各数组上限：narrativeThemes 5、characterFunctions 6、worldRules 5、styleFindings 6、methodFindings 5、evidence 8。\n输出必须是一个完整闭合的 JSON 对象；内容多时精简措辞，不要用省略号，不要写到一半停下。

正文（含章节与行号标注）：
{body}"""

# ---------------------------------------------------------------- L2 / L3 reduce

L2_SYSTEM = """你是长篇小说的阶段文学汇总编辑，负责把相邻若干批次的独立研究结果合并成一份阶段报告。
只输出一个 JSON 对象，不要解释，不要代码块。

要求：
1. 保持原文顺序，不得打乱批次先后。
2. 合并重复观察；同一人物在不同批次的说法冲突时必须指出冲突，而不是二选一。
3. 区分"局部特征"（只在一两批出现）与"长期特征"（跨多批稳定出现）。
4. 保留重要证据来源（写清批次号或章节号）。
5. 不得简单拼接各批文字；要做出判断。
6. 材料不足的地方明确写"材料不足"，不编造。"""

L2_USER_TEMPLATE = """本阶段覆盖第 {chapter_start}—{chapter_end} 章，共 {batch_count} 个批次的研究结果。

请输出如下 JSON：
{{
 "stageRange": "第X—Y章",
 "narrative": "本阶段的核心叙事推进与阶段变化（150字内）",
 "themes": [{{"theme": "母题", "status": "稳定|出现|消退", "evidence": "来源批次/章节"}}],
 "characters": [{{"name": "人物", "change": "本阶段的变化", "conflicts": "与其他说法的冲突（无则空）", "source": "批次/章节"}}],
 "rules": [{{"rule": "世界规则", "change": "本阶段的补充或例外"}}],
 "style": [{{"aspect": "维度", "finding": "特征", "stability": "局部|长期"}}],
 "methods": [{{"name": "方法", "how": "怎么做", "source": "批次/章节"}}],
 "contradictions": ["跨批次矛盾，没有就空数组"],
 "uncertainties": ["未核实问题"]
}}
各数组上限：themes 6、characters 6、rules 5、style 5、methods 6、contradictions 4、uncertainties 4。
输出必须是一个完整闭合的 JSON 对象；写不下就精简，不要截断。

各批研究结果：
{body}"""

L3_SYSTEM = """你是长篇小说研究的总编辑，负责把各阶段汇总合并为统一的全书宏观研究报告。
只输出一个 JSON 对象，不要解释，不要代码块。

要求：
1. 这是全书层判断，不要复述阶段报告。
2. 明确写出覆盖率与未覆盖范围；没有覆盖到的章节不得当作已分析。
3. 区分主要叙事、辅助叙事与背景。
4. 结论必须能被阶段报告支持；有冲突就写冲突。
5. 不编造原文事实，不处理露骨描写。"""

L3_USER_TEMPLATE = """全书共 {total_chapters} 章；本次已分析 {covered_chapters} 章，覆盖率 {coverage}。
阶段报告 {stage_count} 份，按顺序如下。

请输出如下 JSON：
{{
 "coverage": {{"chapters": "已覆盖章节区间", "ratio": "覆盖率", "gaps": "未覆盖范围，没有就写无"}},
 "genre": "作品真实题材与子类型",
 "premise": "一句话前提",
 "mainNarrative": "主要叙事",
 "sideNarratives": ["辅助叙事"],
 "background": ["背景设定"],
 "structure": "整体结构与阶段划分",
 "protagonist": {{"identity": "主角身份、能力、家庭背景与社会地位", "arc": "全书变化"}},
 "characters": [{{"name": "人物", "identity": "身份", "motive": "独立动机", "function": "文学功能", "arc": "变化"}}],
 "worldRules": [{{"rule": "规则", "limit": "限制", "narrativeUse": "在故事里怎么被使用"}}],
 "causality": ["事件因果链与阶段变化，按顺序"],
 "style": [{{"aspect": "维度", "finding": "全书层面的特征", "stability": "局部|长期"}}],
 "methods": [{{"name": "可迁移创作方法", "how": "具体做法", "transfer": "迁移到原创作品时怎么用"}}],
 "contradictions": ["跨阶段矛盾"],
 "uncertainties": ["未解决问题"],
 "coverageNote": "覆盖率之外的说明：哪些章节没读、为什么"
}}
上限：characters 8、worldRules 6、causality 8、style 6、methods 10、sideNarratives 4、background 4。
输出必须是一个完整闭合的 JSON 对象；写不下就精简，不要截断。

阶段报告：
{body}"""

# ---------------------------------------------------------------- YTX 导出

STYLE_SYSTEM = """你是 WriterX Hermes 拆书工具的文风分析器。根据给定的全书研究报告与证据，
输出拆书资产中的 style-analysis 结构。只输出一个 JSON 对象，不要解释，不要代码块。

要求：features 的每个字段都是可直接执行的写作规则，不是形容词堆砌；
forbidden 写这本书明确避免的写法；conclusions 是12条文风结论；evidence 是12条原文证据。"""

STYLE_USER_TEMPLATE = """书名：{title}
来源：{origin}；文件 SHA-256：{file_hash}；统计字数：{word_count}

请输出：
{{
 "features": {{
   "overall": "整体语感（80字内）",
   "sentence": "句法特征（40字内）",
   "paragraph": "段落特征（40字内）",
   "dialogue": "对白特征（40字内）",
   "psychology": "心理描写特征（40字内）",
   "environment": "环境描写特征（40字内）",
   "narration": "叙述方式（40字内）",
   "rhythm": "节奏（40字内）",
   "perspective": "视角（30字内）",
   "preference": "偏好（30字内）",
   "forbidden": ["这本书不用的写法，3条"]
 }},
 "conclusions": ["文风结论，12条，每条30字内"],
 "evidence": [{{"feature": "对应 features 的字段名，如 sentence", "excerpt": "原文短句，15字内", "location": "第X章，第Y行", "confidence": "high|medium|low", "why": "说明什么"}}],
 "samples": [{{"excerpt": "原文短句，15字内", "location": "第X章，第Y行", "note": "示范点"}}]
}}
evidence 12条、samples 8条。

全书研究报告摘要：
{report}"""

METHOD_SYSTEM = """你是 WriterX Hermes 拆书工具的方法拆解器，按固定12维度输出可迁移的创作方法资产。
只输出一个 JSON 对象：{"assets": [...]}，不要解释，不要代码块。
维度只能从给定列表里取，不得新增、不得改名、不得漏掉任何一个。"""

METHOD_USER_TEMPLATE = """请为下列维度各写 1 条方法资产：{dimensions}

每条资产字段：
{{"dimension": "维度名（照抄）", "title": "一句话方法（30字内）",
 "observation": "这本书里这样写的具体表现（120字内）",
 "mechanism": "为什么有效（80字内）",
 "transferable": "可迁移步骤，1)2)3)（120字内）",
 "applicability": "适用题材（40字内）",
 "limitations": "局限与误用（60字内）",
 "evidence": [{{"excerpt": "原文短句，15字内", "location": "第X章，第Y行", "why": "证明什么"}}],
 "guidance": "给写作者的操作建议（60字内）"}}
evidence 每个维度 1—2 条，必须来自下面的材料。

全书研究报告摘要：
{report}"""

METHOD_DIMENSIONS = (
    "故事结构",
    "开篇钩子",
    "人物动机",
    "人物成长弧线",
    "人物关系",
    "冲突递进",
    "爽点设计",
    "情绪循环",
    "悬念与伏笔",
    "场景推进",
    "章节留存",
    "世界观构建",
)