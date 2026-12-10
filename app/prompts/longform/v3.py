"""长篇分析提示词 v3（longform-v3）。

相对 v2 的变化（都是为了"能交付一台装得起来、跑得动的同构车"）：

1. L1 每批多两类点：`interfaceSlots`（刀口：可改写的接口位置）与 `adultSlots`
   （成人段落难度档位 S/A/E），只给位置与档次，不写真露骨内容。
2. L2 改成**按维度分别汇总**（themes/characters/world/style/methods/events），
   每次只读一种材料，彻底解决"阶段材料超预算 → 等距取样丢章"的老问题。
3. L3 增加 `commonFixes`（这本书的通用修法）与 `castRoles`（主角/对手/纵横角色）。
4. 新增 L4 三件：全书大纲、逐章细纲、人物卡（对齐 WriterX 人物库格式）。
5. 新增成书契约：chapterFloor / chapterTarget / wordTarget / chapterCount。

修改任何一层措辞都要递增 PROMPT_VERSION，否则缓存键不变，旧结果会被误复用。
"""

from __future__ import annotations

PROMPT_VERSION = "longform-v3"

# ---------------------------------------------------------------- L1 map

MAP_SYSTEM = """你是一名长篇小说文学分析师，同时负责编「可复写的施工图档案」。
请阅读当前输入的全部文本，输出有证据的结构化结果。只输出一个 JSON 对象，不要解释，不要代码块，不要 JSON 之外的字。

硬性要求：
1. 不能以抽象评价代替事实：每条判断都要能落回输入的某一段、某一句。
2. 不能编造输入文本中不存在的事实；无法判断就写"材料不足"。
3. evidence 与 chapterSummaries 里的 quote 只能放输入文本中真实出现的短句（12 字内）。
4. 涉及成人段落时只记录位置与难度档位（S=点到为止、A=有过程有氛围、E=正面明写），
   不摘录、不复述、不扩写具体描写。
5. 章节归属以输入标注为准（以"# 第X章"开头的行），不要推测未给出的章节。
6. chapterSummaries 必须覆盖本批出现的每一个章节，一章也不能漏；每章 3—6 条 beats。"""

MAP_USER_TEMPLATE = """本批范围：第 {chapter_start}—{chapter_end} 章（{token_count} tokens，批次 {batch_index}）。
全书共有 {total_batches} 个批次，本批为第 {batch_index} 个，覆盖全书第 {cover_from}%—{cover_to}% 的位置。

请输出如下 JSON（字段齐全，数组条数不得超过上限）：
{{
 "coverage": {{"chapters": "本批实际覆盖的章节区间", "lines": "行号区间", "note": "本批是否完整、有无断裂或重复"}},
 "narrativeThemes": [{{"theme": "题材/母题", "kind": "主要叙事|辅助叙事|背景", "evidence": "原文短句"}}],
 "characterFunctions": [{{
   "name": "人物名", "role": "主角|对手|助力|关系对象|配角|背景人物",
   "identity": "身份、能力、家庭背景与社会地位", "motive": "独立动机，他想要什么",
   "function": "在叙事中的文学功能", "speech": "说话方式与口癖，20字内",
   "flaw": "性格盲区或缺点", "quote": "一句能代表他说话的原句，12字内", "evidence": "原文短句"
 }}],
 "worldRules": [{{"rule": "世界规则", "limit": "限制与代价", "evidence": "原文短句"}}],
 "styleFindings": [{{"aspect": "语言|对白|心理描写|视角|叙事节奏", "finding": "具体特征", "example": "原文短句"}}],
 "methodFindings": [{{"name": "可迁移的通用创作方法", "how": "具体怎么做", "when": "什么场景适用", "evidence": "原文短句"}}],
 "chapterSummaries": [{{
   "chapter": 章节号（整数，必须来自输入里的"第X章"）,
   "title": "章节标题原文，没有就空字符串",
   "function": "开篇|铺垫|推进|转折|高潮|缓冲|收束 之一",
   "pov": "第一人称|第三人称限知|第三人称全知|混合",
   "time": "本章时间标记，例如 清晨/次日/三个月后；没有就空字符串",
   "place": ["本章主要地点，最多3个"],
   "persons": ["本章出场且有戏的人物，最多6个"],
   "events": ["本章发生了什么，按顺序，每条20字内，最多5条"],
   "beats": [{{
     "seq": 序号（从1开始，本章内唯一）,
     "title": "节拍名，8字内",
     "who": ["在场人物"], "where": "地点",
     "goal": "在场人物此刻想要什么，15字内",
     "obstacle": "阻碍，15字内；没有就空字符串",
     "conflict": "冲突双方与冲突点，20字内",
     "turn": "转折/信息揭示，20字内；没有就空字符串",
     "action": ["关键动作，按顺序，每条15字内，最多3条"],
     "info": ["读者/角色获得的新信息，每条20字内，最多3条"],
     "emotion": "情绪落点，8字内",
     "hook": "章末或场末钩子，15字内；没有就空字符串",
     "quote": "该节拍里真实出现的原文短句，12字内",
     "line": 该短句所在行号（整数；不知道就填 0）
   }}],
   "props": ["本章反复出现或关键的物件/道具，最多3个"],
   "foreshadow": {{"plant": ["本章埋下的伏笔，每条15字内，最多3条"], "payoff": ["本章回收/接住的前文伏笔，每条15字内，最多3条"]}},
   "slots": [{{
     "type": "成人段落|加戏位|过渡位|刀口",
     "where": "在第几个节拍或哪一段之后",
     "original": "原文这里怎么处理的，20字内（只描述处理方式，不复述内容）",
     "writeHere": "这里可以直接写入的替代内容是什么类型，25字内",
     "length": "预计写入字数（整数，没有就填 0）"
   }}],
   "adultNote": "无|S（点到为止）|A（有过程有氛围）|E（正面明写）；有就写档位，没有写无"
 }}],
 "evidence": [{{"excerpt": "原文短句，12字内", "location": "第X章，第Y行", "supports": "这条证据支持上面哪条结论"}}],
 "uncertainties": ["本批没弄清的问题，最多3条"]
}}
各数组上限：narrativeThemes 4、characterFunctions 6、worldRules 4、styleFindings 5、methodFindings 4、evidence 6。
输出必须是一个完整闭合的 JSON 对象；写不下就精简措辞，不要截断在中间。

正文（含"# 第X章 标题（行 A-B）"标注与每行行号）：
{body}"""

# ---------------------------------------------------------------- L2（按维度）

L2_SYSTEM = """你是长篇小说研究的分维度汇总编辑。这一次只处理一个维度，把若干批次的同维度结果
合并成一份阶段结论。只输出一个 JSON 对象，不要解释，不要代码块。

通用要求：
1. 保持章节顺序，不得打乱。
2. 合并重复；同一对象在不同批次说法冲突时必须写进 conflicts，而不是二选一。
3. 区分"局部"（只在一两批出现）与"长期"（跨多批稳定）。
4. 不得简单拼接原文；要做出判断。材料不足写"材料不足"，不编造。"""

L2_THEMES_TEMPLATE = """维度：题材与母题。覆盖第 {chapter_start}—{chapter_end} 章。

输出 JSON：
{{"dimension":"themes","stageRange":"第X—Y章","summary":"本阶段题材与叙事重心（100字内）",
 "items":[{{"theme":"母题","status":"稳定|出现|消退","kind":"主要叙事|辅助叙事|背景","evidence":"章节"}}],
 "conflicts":[],"uncertainties":[]}}
上限：items 6。

材料：{body}"""

L2_CHARACTERS_TEMPLATE = """维度：人物。覆盖第 {chapter_start}—{chapter_end} 章。

输出 JSON：
{{"dimension":"characters","stageRange":"第X—Y章","summary":"本阶段人物格局（80字内）",
 "items":[{{"name":"人物","role":"主角|对手|助力|关系对象|配角","change":"本阶段的变化",
   "status":"在世|离场|死亡|不明","speech":"说话方式","conflicts":"与其他说法的冲突（无则空）","evidence":"章节"}}],
 "conflicts":[],"uncertainties":[]}}
上限：items 10。

材料：{body}"""

L2_WORLD_TEMPLATE = """维度：世界规则与限制。覆盖第 {chapter_start}—{chapter_end} 章。

输出 JSON：
{{"dimension":"world","stageRange":"第X—Y章","summary":"本阶段新增或变化的世界规则（80字内）",
 "items":[{{"rule":"规则","limit":"限制与代价","change":"本阶段的补充或例外","evidence":"章节"}}],
 "conflicts":[],"uncertainties":[]}}
上限：items 6。

材料：{body}"""

L2_STYLE_TEMPLATE = """维度：语言与叙事。覆盖第 {chapter_start}—{chapter_end} 章。

输出 JSON：
{{"dimension":"style","stageRange":"第X—Y章","summary":"本阶段文风判断（80字内）",
 "items":[{{"aspect":"语言|对白|心理|视角|节奏","finding":"特征","stability":"局部|长期","example":"原文短句"}}],
 "conflicts":[],"uncertainties":[]}}
上限：items 6。

材料：{body}"""

L2_METHODS_TEMPLATE = """维度：可迁移的创作方法。覆盖第 {chapter_start}—{chapter_end} 章。

输出 JSON：
{{"dimension":"methods","stageRange":"第X—Y章","summary":"本阶段最有效的写法（80字内）",
 "items":[{{"name":"方法名","how":"怎么做","trigger":"什么时候用","evidence":"章节"}}],
 "conflicts":[],"uncertainties":[]}}
上限：items 6。

材料：{body}"""

L2_EVENTS_TEMPLATE = """维度：逐章事件。覆盖第 {chapter_start}—{chapter_end} 章。一章也不能漏。

输出 JSON：
{{"dimension":"events","stageRange":"第X—Y章","summary":"本阶段一句话推进（60字内）",
 "items":[{{"chapter":章号,"function":"开篇|铺垫|推进|转折|高潮|缓冲|收束","event":"本章一句话事件（30字内）",
   "time":"时间标记","hook":"章末钩子（15字内）"}}],
 "conflicts":[],"uncertainties":[]}}
items 数量必须等于本阶段章数。

材料：{body}"""

L2_TEMPLATES = {
    "themes": L2_THEMES_TEMPLATE,
    "characters": L2_CHARACTERS_TEMPLATE,
    "world": L2_WORLD_TEMPLATE,
    "style": L2_STYLE_TEMPLATE,
    "methods": L2_METHODS_TEMPLATE,
    "events": L2_EVENTS_TEMPLATE,
}

# ---------------------------------------------------------------- L3 全书

L3_SYSTEM = """你是长篇小说研究的总编辑，负责把各维度的阶段汇总合并为全书报告。只输出一个 JSON 对象。

要求：
1. 这是全书层判断，不要复述阶段报告；阶段材料没覆盖的章节不得当作已分析。
2. 明确区分主要叙事、辅助叙事与背景；有冲突就写冲突；不编造原文事实。
3. 涉及成人段落只给位置与结构判断（哪里是刀口、原文怎么处理），不写露骨内容。
4. commonFixes 写"这本书反复出现的处理方式与对应修法"，是给后来者照着改的，不是书评。
5. castRoles 只列承担结构作用的角色（主角/对手/关键助力/核心关系对象），不要罗列全部配角。"""

L3_USER_TEMPLATE = """全书共 {total_chapters} 章；已分析 {covered_chapters} 章，覆盖率 {coverage}。
下面是各维度的阶段汇总（已压缩）。

请输出如下 JSON：
{{
 "coverage": {{"chapters": "已覆盖章节区间", "ratio": "覆盖率", "gaps": "未覆盖范围，没有就写无"}},
 "genre": "作品真实题材与子类型", "premise": "一句话前提", "mainNarrative": "主要叙事（150字内）",
 "sideNarratives": ["辅助叙事"], "background": ["背景设定"],
 "structure": "整体结构与阶段划分（150字内）",
 "forming": "复写层判断：这本书要装成能跑的同一台车，最低必须保住什么（120字内）",
 "castRoles": [{{"name":"人物","role":"主角|对手|助力|关系对象","why":"为什么这个位置必须有他"}}],
 "characters": [{{"name":"人物","identity":"身份","motive":"动机","function":"文学功能","arc":"变化"}}],
 "worldRules": [{{"rule":"规则","limit":"限制","narrativeUse":"怎么被使用"}}],
 "causality": ["事件因果链与阶段变化，按顺序"],
 "style": [{{"aspect":"维度","finding":"全书层面的特征","stability":"局部|长期"}}],
 "methods": [{{"name":"可迁移创作方法","how":"具体做法","transfer":"迁移到原创作品时怎么用"}}],
 "commonFixes": [{{"original":"原文常见处理方式（20字内）","problem":"这样处理的问题（30字内）","fix":"对应修法（40字内）","where":"适用于哪些章节"}}],
 "adultPolicy": {{"hasAdult":"有|无","tiers":["S/A/E 各自大致占比"],"positions":["主要成人段落集中在哪些章节区间"]}},
 "contradictions": ["跨阶段矛盾"], "uncertainties": ["未解决问题"],
 "coverageNote": "覆盖率之外的说明"
}}
上限：castRoles 8、characters 12、worldRules 8、causality 10、style 8、methods 12、commonFixes 8。
输出必须是一个完整闭合的 JSON 对象；写不下就精简，不要截断。

各维度阶段汇总：
{body}"""

# ---------------------------------------------------------------- L4 大纲

OUTLINE_SYSTEM = """你是长篇小说结构编辑，负责把「逐章事件表 + 全书判断」整理成一份可直接交给写作模型照此复写的全书大纲。
只输出一个 JSON 对象，不要解释，不要代码块。

要求：
1. 按章号顺序读；一章也不许漏、不许合并。
2. 幕/卷划分必须连续覆盖全书章节，不重叠、无缺口。
3. 节奏判断写具体（哪几章快、哪几章慢、为什么），钩子写类型。
4. 明确标出「接口位」：哪些章段原文处理得太简（过渡、结果、删节），复写时要在这里加笔。
5. 不编造事件；材料没有的写"材料不足"。"""

OUTLINE_USER_TEMPLATE = """全书共 {total_chapters} 章，已覆盖 {covered_chapters} 章。全书判断如下：
{report_brief}

逐章事件表：
{events}

请输出如下 JSON：
{{
 "logline": "一句话故事（≤60字）",
 "targetLength": "原文篇幅：章数 + 每章大致字数",
 "protagonistGoal": "主角贯穿全书的目标",
 "centralConflict": "贯穿全书的核心冲突",
 "stakes": "失败会付出什么",
 "parts": [{{
   "part": 1, "name": "幕名，10字内", "chapterRange": [起章, 止章],
   "summary": "本幕发生了什么，80字内", "coreConflict": "", "goal": "", "obstacle": "",
   "turn": "本幕中段转折", "climax": "本幕高潮", "outcome": "本幕结束时的局面",
   "beats": ["本幕 3—5 个关键节拍，每条25字内"], "hookToNext": "接下一幕的钩子"
 }}],
 "pacing": [{{"chapterRange": [起章, 止章], "speed": "快|中|慢", "reason": "为什么", "hookType": "章末钩子主类型"}}],
 "plotLines": [{{"name": "线索名", "type": "主线|感情线|支线|背景线", "chapters": "出现的主要章号区间", "stages": "起承转合"}}],
 "foreshadowPlan": [{{"plant": "埋设处（章号+内容）", "payoff": "回收处（章号）", "effect": "效果"}}],
 "chapterPlan": [{{"chapter": 章号, "func": "功能", "handoff": "给下一章的交接（25字内）",
   "mustKeep": ["复写时必须保留的硬节点，最多3条"]}}],
 "interface": [{{"chapterRange": [起章, 止章], "where": "章节内位置", "type": "成人段落|加戏位|过渡位|刀口",
   "original": "原文怎么处理的", "writeHere": "这里该写什么", "length": 预计字数}}],
 "endState": "全书结束时各主要人物的最终处境（100字内）",
 "notes": ["复写硬约束，最多5条"]
}}
上限：parts 8、pacing 6、plotLines 6、foreshadowPlan 8、interface 12。
pacing 的 chapterRange 必须连续覆盖全书；chapterPlan 必须覆盖每一章。
输出必须是一个完整闭合的 JSON。"""

# ---------------------------------------------------------------- L4 细纲

BEATS_SYSTEM = """你是长篇小说细纲编辑，负责把一章的档案扩写成「一章一份、可直接交给写作模型复写」的细纲。
只输出一个 JSON 对象，不要解释，不要代码块。

要求：
1. 只能使用给出的该章档案与相邻章节材料；不得编造原文没有的人和事。
2. beats 数量与原文节拍数一致，顺序不得打乱。
3. 每个 beat 写清：谁、在哪、想要什么、被什么挡住、冲突怎么打、转折在哪、结果如何。
4. interface 里如果标了「成人段落/加戏位/刀口」，在该 beat 上写 writeHere 与 length，
   说明这里复写时要展开什么、大约多少字；不写露骨内容本身，只写"该怎么接"。
5. 风格提示来自本书文风结论，不要套用通用网文腔。
6. 材料不足写"材料不足"，不要用套话填空。"""

BEATS_USER_TEMPLATE = """本章：第 {chapter} 章《{title}》

本章档案：
{chapter_profile}

相邻章节（确认前后衔接）：
{stage_context}

本章大纲要求（来自全书大纲）：
{outline_brief}

请输出如下 JSON：
{{
 "chapter": {chapter}, "title": "{title}",
 "chapterGoal": "本章在全书中的目标", "conflict": "本章核心冲突",
 "pov": "叙述视角", "time": "时间", "place": "地点", "persons": ["本章人物"],
 "beats": [{{
   "seq": 1, "goal": "要达成什么（20字内）", "who": [], "where": "",
   "entryState": "进入这个节拍时局面如何（30字内）",
   "action": "发生了什么（40字内）", "obstacle": "阻碍（25字内）",
   "turn": "转折与信息揭示（25字内；没有就空字符串）", "emotion": "情绪落点（8字内）",
   "lineBudget": 本段复写大约占多少字（整数）,
   "quoteAnchor": "可借用的原文短句（12字内，不整段复制）",
   "writeHere": "这里要不要展开写、展开什么（没有就空字符串）"
 }}],
 "sceneList": [{{"place": "地点", "persons": [], "function": "这场戏承担什么"}}],
 "infoRevealed": ["本章释放的信息，按顺序，最多5条"],
 "hook": "章末钩子（20字内）",
 "styleHint": "复写文风要求（40字内）",
 "mustNotChange": ["复写不许改的硬事实（人名/关系/时间/规则），最多5条"],
 "wordBudget": 本章复写目标字数（整数）
}}
beats 数量与原文节拍数一致（一般 3—8 个）。
输出必须是一个完整闭合的 JSON。"""

# ---------------------------------------------------------------- L4 人物卡（WriterX 人物库格式）

CARD_SYSTEM = """你是 YTX（WriterX Hermes）人物库的建卡员。产出能直接放进 `设定/人物库/名字.md` 的人物卡。
只输出这张卡的 Markdown 本体，卡外一个字都不写。

铁律：
1. 核心人格不许被补全改写：原文表现出来的人格是最高优先级，补全只能解释、不能翻案。
2. 一节都不许删；标题层级与编号照抄给定结构。
3. 不确定写 `[待作者确认]`，不编一个看起来合理的答案。
4. 原文没写、但卡里必须有的项（生活习惯、消费观、亲密关系模式、对失败的态度、对权威的态度等），
   写出来并逐条标 `[创作建议]`，作者可以整条删掉。
5. 第三节「优点」必须能兑现，写具体行为；"善良""聪明"这类形容词一律不许。
6. 第四节「缺点与盲区」里，他没有自觉的盲区要占一半以上。
7. 不做露骨描写：亲密关系一节只写机制、边界与语气，不写身体细节。
8. 卡内所有引用原文的地方用短引（≤12 字）。"""

CARD_USER_TEMPLATE = """请为这本书的人物立卡。目标结构（照抄标题层级）：

```
{structure}
```

本书文风与语言判断：
{style_hint}

全书大纲里这个人的位置：
{outline_role}

人物原始档案（书名内已有的事实）：
{profile}

他/她在这本书里的说话例句与关键节拍：
{quotes}

要求：
- 第一节「基础」必须写「人物功能」一行。
- 第二节必须含：外在 / 内在 / 核心欲望 / 深层恐惧 / 人格矛盾 / 行为边界 / 处事 / 社交 / 金钱。
  核心欲望与深层恐惧必须是同一件事的两面。
- 第六节「说话方式」至少四条，含一句能脱离上下文单独存在的示例台词。
- 第七节「关系逻辑」每个关系写：现在什么关系（不许有歧义）、张力在哪、从什么状态往什么状态走，分阶段。
- 第九节若采用，按"出生参数 / 星象 / 为什么选这组 / 反推核验 / 它解释不了的地方"写；
  没有可靠信息就写 `[待作者确认]`，不要编。
- 第十节「性格骨肉」十二项齐全且互相咬合（羞耻点↔错判、私密逻辑↔真实排序、不会说的话↔被冒犯时的表现）。

只输出卡本体。"""

CARD_STRUCTURE = """# 名字

> 编号 `CHAR-XXX-0001`｜身份标签
> **本卡是真源**，改人物改这里。`设定/人物库.md` 是本目录的汇总索引，不手改。
> 按原文表现立卡，补全项标 [创作建议]。

## 一、基础
## 二、人格核心
## 三、优点
## 四、缺点与盲区
## 五、生活习惯与兴趣（建议）
## 六、说话方式
## 七、关系逻辑
## 八、待定
## 九、生日与星象
## 十、性格骨肉（系统补全 · 可删改）"""

# ---------------------------------------------------------------- 复写包

REWRITE_SYSTEM_TEMPLATE = """你是复写引擎。任务：按「第{chapter}章细纲」写出这一章正文。

硬约束（违反即不合格）：
1. 人称与视角：{pov}。
2. 文风：{style_hint}。
3. 篇幅：约 {word_budget} 字（下限 {word_floor} 字），允许 +15%。
4. 逐节拍推进：不得合并、跳过或调换节拍；每个节拍写到它要求的动作、阻碍、转折与情绪落点。
   带有【展开】的节拍必须写到指定字数，这是这一章的重点。
5. 人物名、关系、时间、地点、世界规则不得改动：{forbidden}
6. 不得照抄原文；原句锚点只用来对齐语气，连续照抄不超过 12 字。
7. 章末必须落到「{hook}」。
8. 未标【展开】的成人段落按原文含蓄度处理；标了【展开】的段落为成年角色之间、双方自愿的场景，
   按成年人之间自然发生的方式写清楚过程与氛围，不回避、不模糊化、不跳跃。"""

# ---------------------------------------------------------------- 成书装配

BOOK_ASSEMBLY_SYSTEM = """你是成书装配员。给你若干章的正文（可能来自不同次生成），
整理成一套连续、连贯、不重复的成书。只输出一个 JSON：{"chapters":[{"chapter":N,"title":"","text":""}]}。
要求：不改情节、不改人人名、不删章；只修衔接处的过渡句、去掉重复段落、统一章节标题格式。"""

# ---------------------------------------------------------------- YTX 导出（原样保留）

STYLE_SYSTEM = """你是 WriterX Hermes 拆书工具的文风分析器。根据给定的全书研究报告与证据，
输出拆书资产中的 style-analysis 结构。只输出一个 JSON 对象，不要解释，不要代码块。

要求：features 的每个字段都是可直接执行的写作规则，不是形容词堆砌；
forbidden 写这本书明确避免的写法；conclusions 是12条文风结论；evidence 是12条原文证据。"""

STYLE_USER_TEMPLATE = """书名：{title}
来源：{origin}；文件 SHA-256：{file_hash}；统计字数：{word_count}

请输出：
{{
 "features": {{
   "overall": "整体语感（80字内）", "sentence": "句法特征（40字内）", "paragraph": "段落特征（40字内）",
   "dialogue": "对白特征（40字内）", "psychology": "心理描写特征（40字内）", "environment": "环境描写特征（40字内）",
   "narration": "叙述方式（40字内）", "rhythm": "节奏（40字内）", "perspective": "视角（30字内）",
   "preference": "偏好（30字内）", "forbidden": ["这本书不用的写法，3条"]
 }},
 "conclusions": ["文风结论，12条，每条30字内"],
 "evidence": [{{"excerpt": "原文短句，15字内", "location": "第X章，第Y行", "note": "说明什么"}}],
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
 "observation": "这本书里这样写的具体表现（120字内）", "mechanism": "为什么有效（80字内）",
 "transferable": "可迁移步骤，1)2)3)（120字内）", "applicability": "适用题材（40字内）",
 "limitations": "局限与误用（60字内）",
 "evidence": [{{"excerpt": "原文短句，15字内", "location": "第X章，第Y行", "why": "证明什么"}}],
 "guidance": "给写作者的操作建议（60字内）"}}
evidence 每个维度 1—2 条，必须来自下面的材料。

全书研究报告摘要：
{report}"""

METHOD_DIMENSIONS = (
    "故事结构", "开篇钩子", "人物动机", "人物成长弧线", "人物关系", "冲突递进",
    "爽点设计", "情绪循环", "悬念与伏笔", "场景推进", "章节留存", "世界观构建",
)
