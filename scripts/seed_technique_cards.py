"""Seed the first 10 technique cards from 《马之途》 (V2.0 layer 5/6/7).

Every quote below is taken verbatim from the indexed chapter text; the repo
validates each one against the database before inserting, so a wrong citation
fails the seed instead of shipping a fake evidence trail.

Run inside the container:
    python scripts/seed_technique_cards.py
"""

from __future__ import annotations

import sys

sys.path.insert(0, "/app")

from sqlalchemy import create_engine, text

from app.config import get_settings
from app.db import technique_repo as repo

BOOK_ID = 1
VERSION = 1

CARDS = [
    # ---------------------------------------------------------------- director
    {
        "technique_id": "director-cold-open-outcome-first",
        "technique_name": "冷开场：先给结果，再补动机",
        "target_department": "director",
        "layer": "scene",
        "problem_to_solve": "开篇读者没有耐心等铺垫，需要一个立刻成立的强事件。",
        "narrative_purpose": "用不可逆的结果（两死两伤）把读者钉住，再回头交代为什么会走到这一步，动机因此比平铺直叙更有重量。",
        "trigger_conditions": ["第一章/开卷第一场", "主角尚未建立同情", "事件本身极端且不可逆"],
        "mechanism": "把时间顺序倒过来：先呈现高潮结果的画面，再让读者跟着人物回到那个决定之前。读者带着'他怎么会走到这一步'的疑问读动机段，普通的穷困描写也会变得有指向。",
        "execution_steps": [
            "第一段只写结果画面，不解释原因",
            "结果必须具体到数字或可见物（两死两伤、铝箱子、酒瓶）",
            "第二段回退到决定发生前，交代唯一必要的动机",
            "结尾把伏笔交给一个物件，而不是解释",
        ],
        "applicable_scenarios": ["悬疑/犯罪开篇", "人物前史需要在一章内交代完", "短篇或单场景切入"],
        "contraindications": ["读者需要先建立情感再承受冲击的温情题材", "结果本身不够强，倒叙只会显得故弄玄虚"],
        "common_misuse": ["结果写成概述而非画面", "倒叙回去后动机给得过多，冲淡悬念"],
        "transferable_variants": ["先给尸检报告，再回到死者最后一天", "先给判决书，再写案发当晚"],
        "overuse_effect": "每章都用会让读者疲劳，且倒叙次数多了会失去'这一次不一样'的信号。",
        "confidence": "observed",
        "evidence_locations": [
            {"chapter_index": 1, "scene_id": 1, "quote": "结婚一年多，马识途一咬牙，借钱买了辆二手小货车。"},
            {"chapter_index": 1, "scene_id": 1, "quote": "两死两伤，这座小城第一次出现在全国特大新闻中。"},
        ],
    },
    {
        "technique_id": "director-space-as-pressure",
        "technique_name": "空间即压力：把对峙关进窄场",
        "target_department": "director",
        "layer": "scene",
        "problem_to_solve": "多方冲突容易写成散乱的群架，读者分不清谁在威胁谁。",
        "narrative_purpose": "用物理空间的收窄替作者做调度：谁在车里、谁在车外、谁被挡在中间，位置本身就是权力关系。",
        "trigger_conditions": ["三人以上对峙", "存在明确的空间边界（车、门、走廊、柜台）", "一方掌握武力或通行权"],
        "mechanism": "先把人物安置在有限空间里，再让外部力量封住出口。冲突一旦发生，人物的移动方向就被空间限定，动作自然产生先后与主次，不需要额外解释。",
        "execution_steps": [
            "先写空间与站位，只写位置不写情绪",
            "让外力封住唯一出口",
            "第一击落在'挡路的人'身上，而不是主角",
            "把主角的逃生写成空间缺口，而不是能力碾压",
        ],
        "applicable_scenarios": ["公路/车内对峙", "室内谈判破裂", "走廊或楼梯追逐"],
        "contraindications": ["需要表现开阔战场调度的大场面", "人物关系尚未交代清楚时直接用空间压迫"],
        "common_misuse": ["空间只写一次就丢，后面又变成空地打斗", "站位没交代，读者不知道谁在谁背后"],
        "transferable_variants": ["电梯里三方对峙", "柜台内外、门禁前后"],
        "overuse_effect": "连续几场都靠窄场，会让读者产生幽闭疲劳，也掩盖人物自身的行动力。",
        "confidence": "observed",
        "evidence_locations": [
            {"chapter_index": 6, "scene_id": 4, "quote": "忽然，眼前头，几辆车横停在公路上"},
            {"chapter_index": 6, "scene_id": 4, "quote": "老刘停车，摇下车窗，一个光头凑过来"},
        ],
    },
    {
        "technique_id": "director-time-stretch-at-wound",
        "technique_name": "时间拉伸：在伤口处放慢",
        "target_department": "director",
        "layer": "scene",
        "problem_to_solve": "重伤或死亡场面容易被一句'他死了'带过，读者没有痛感。",
        "narrative_purpose": "把叙事速度降到最慢，让读者和人物一起卡在那几秒里，生理细节替代抒情。",
        "trigger_conditions": ["不可逆的身体伤害", "人物仍清醒", "需要一个情感转折点"],
        "mechanism": "伤害发生后不推进情节，改为逐帧写身体与动作：拖出来的东西、塞回去的动作、手上的血、抬头看到的月亮。信息量很小，但时间被拉长，读者的注意力被迫停在伤口上。",
        "execution_steps": [
            "先给一句极短的陈述句宣布伤害",
            "紧接着写一个具体的身体动作",
            "插入一个与痛苦无关的环境细节（月亮、雨声）",
            "最后才让人物说话，台词要短",
        ],
        "applicable_scenarios": ["重伤/濒死", "告别", "真相揭露的瞬间"],
        "contraindications": ["喜剧或快节奏动作段落", "伤害由配角承受且无叙事功能"],
        "common_misuse": ["拉长时间却只写形容词", "环境细节抢戏，读者以为要转场"],
        "transferable_variants": ["产房外的几分钟", "溺水时的水下视角"],
        "overuse_effect": "每次受伤都放慢，会让暴力失去重量，变成慢镜头展览。",
        "confidence": "observed",
        "evidence_locations": [
            {"chapter_index": 6, "scene_id": 4, "quote": "马识途说，等会儿，我肠子出来了。"},
            {"chapter_index": 6, "scene_id": 4, "quote": "邵坤满手都是血，他抬头望着月亮，大的像个盘子"},
        ],
    },
    {
        "technique_id": "director-sound-counterpoint",
        "technique_name": "声音反差：用不相干的声音压住惨烈",
        "target_department": "director",
        "layer": "scene",
        "problem_to_solve": "惨烈场面直接写哭喊会显得廉价。",
        "narrative_purpose": "用日常声音（相声、鞭炮、雨打铁皮）与画面的残酷形成错位，让读者自己感到不适，而不是被作者告知。",
        "trigger_conditions": ["暴力或死亡正在发生", "现场有可用的日常声源", "需要克制情绪表达"],
        "mechanism": "把环境音写成与情节无关的娱乐性声音，人物在声音里继续做日常动作。声音越轻松，画面越冷。",
        "execution_steps": [
            "选一个与死亡无关的日常声源",
            "让配角对它做出正常反应",
            "主角的惨烈动作在同一段里完成",
            "不解释这个反差",
        ],
        "applicable_scenarios": ["葬礼/凶案现场", "黑色幽默段落", "需要压住煽情的收尾"],
        "contraindications": ["抒情为主的散文式段落", "声音来源不合理会显得刻意"],
        "common_misuse": ["反差写得太满，作者出来点题", "声音与画面毫无关系，读者只觉得乱"],
        "transferable_variants": ["凶案现场隔壁在放儿歌", "停电的手术室里手机铃声"],
        "overuse_effect": "重复使用会让'冷漠'变成套路，读者提前预判作者要表达冷。",
        "confidence": "observed",
        "evidence_locations": [
            {"chapter_index": 6, "scene_id": 4, "quote": "小雨淅淅沥沥，打在房檐铁皮上，很响。"},
            {"chapter_index": 6, "scene_id": 4, "quote": "老刘说，气氛怎么这么沉重？听段相声吧。"},
        ],
    },
    # --------------------------------------------------------------- character
    {
        "technique_id": "character-body-before-answer",
        "technique_name": "身体先于回答：用僵住代替台词",
        "target_department": "character",
        "layer": "character",
        "problem_to_solve": "人物心虚时直接写'他害怕'，读者只收到结论。",
        "narrative_purpose": "让身体先暴露真实状态，台词再补一个无关的客套，形成'说的'与'做的'不一致，读者因此获得判断权。",
        "trigger_conditions": ["人物被问到不愿回答的问题", "人物有需要隐藏的过去", "当前关系不允许直接冲突"],
        "mechanism": "把回答写成动作的失败：僵住、慢慢坐下、把手放在腿中间。台词给一个转移话题的日常句。两个信息一冲突，潜台词就成立了。",
        "execution_steps": [
            "问句要短、直指核心",
            "回答先不写，先写一个停顿或失败的肢体动作",
            "再给一句回避性的日常台词",
            "作者不解释他在隐瞒什么",
        ],
        "applicable_scenarios": ["父子/夫妻久别重逢", "审讯与试探", "隐瞒身份的初次见面"],
        "contraindications": ["快节奏动作段落", "人物已经公开摊牌"],
        "common_misuse": ["动作和台词都写得很满，读者不需要推断", "每次都用'僵住'，变成口头禅"],
        "transferable_variants": ["夹菜的手停在半空", "点烟点了两次没点着"],
        "overuse_effect": "所有人物都用同一种身体反应，人物之间就没有区别了。",
        "confidence": "observed",
        "evidence_locations": [
            {"chapter_index": 6, "scene_id": 4, "quote": "马识途的身体就僵住，缓缓坐下。"},
            {"chapter_index": 6, "scene_id": 4, "quote": "马识途无所适从的把手放在腿中间"},
        ],
    },
    {
        "technique_id": "character-address-chain",
        "technique_name": "称谓链：称呼当权力刻度",
        "target_department": "character",
        "layer": "character",
        "problem_to_solve": "关系恶化只能靠旁白说明，人物之间听起来始终一个调。",
        "narrative_purpose": "用同一对人物在不同阶段的称呼变化，标出关系的实际距离与权力倾斜，不需要任何解释性文字。",
        "trigger_conditions": ["同一对人物跨多个场景", "关系会发生变化", "存在长幼、阶层或亲疏差"],
        "mechanism": "称呼不是礼貌问题，是站位问题。先给一个亲近或中性的称呼，冲突升级时换成带侮辱性的称呼，和解或抽离时换成无称呼的祈使句。读者靠称谓的变化读出人物此刻把对方放在什么位置。",
        "execution_steps": [
            "初次见面确定一个基准称呼",
            "冲突顶点换成最伤人的那个称呼",
            "关系冷却后改成不带称呼的祈使句（你自首去吧）",
            "全程不解释称呼变化",
        ],
        "applicable_scenarios": ["亲子冲突", "上下级关系变化", "长线关系堕落或修复"],
        "contraindications": ["单场景短篇，关系没有变化空间", "称谓体系读者不熟悉（需先建立）"],
        "common_misuse": ["称呼变化没有事件支撑，读者觉得突兀", "把脏话当唯一手段，失去刻度感"],
        "transferable_variants": ["从'老师'到'老东西'到直呼其名", "从'您'到'你'到不称呼"],
        "overuse_effect": "一场戏内反复换称呼，会让读者以为人物在演戏。",
        "confidence": "observed",
        "evidence_locations": [
            {"chapter_index": 6, "scene_id": 4, "quote": "邵坤说，爸，你害怕看我么？"},
            {"chapter_index": 6, "scene_id": 4, "quote": "日你妈的，你是个什么狗畜生？"},
            {"chapter_index": 6, "scene_id": 4, "quote": "邵坤瘫坐在那，说，见完了，你自首去吧。"},
        ],
    },
    {
        "technique_id": "character-question-ladder",
        "technique_name": "追问阶梯：沉默—回避—逼问三段",
        "target_department": "character",
        "layer": "character",
        "problem_to_solve": "关键信息靠人物主动交代，显得廉价且不真实。",
        "narrative_purpose": "把信息揭露拆成三级压力：先冷场，再用日常琐事回避，最后用具体物证逼问，信息是在压力下被挤出来的。",
        "trigger_conditions": ["一方掌握另一方想要的信息", "双方力量不对等", "存在一个可验证的物证或细节"],
        "mechanism": "第一轮问完给沉默，第二轮对方用无关话题岔开，第三轮提问者拿出只有当事人知道的细节，对方无法再装。每一轮都提高具体性，降低退路。",
        "execution_steps": [
            "第一问用开放句，只换来沉默",
            "让被问者主动转移话题（抽烟、洗脸、听相声）",
            "第三问换成带具体数字或物件的问句",
            "答案只给一半，剩下的留给下一场",
        ],
        "applicable_scenarios": ["审讯", "亲人逼问旧事", "对手摊牌前的试探"],
        "contraindications": ["时间压力极大的动作段", "被问者本来就想说"],
        "common_misuse": ["三级压力节奏一样，读者感觉在原地打转", "物证是临时编的，前面没有铺垫"],
        "transferable_variants": ["用旧照片逼问", "用一句只有家里人才知道的绰号"],
        "overuse_effect": "每场都三段逼问，人物会显得只会审人，不会交流。",
        "confidence": "observed",
        "evidence_locations": [
            {"chapter_index": 6, "scene_id": 4, "quote": "邵坤问了他一直想知道的问题。"},
            {"chapter_index": 6, "scene_id": 4, "quote": "你到底抢了多少钱？箱子里，是不是钱？"},
        ],
    },
    # ------------------------------------------------------------------- prose
    {
        "technique_id": "prose-object-as-proof",
        "technique_name": "物件做证据：让物代替推理",
        "target_department": "prose",
        "layer": "expression",
        "problem_to_solve": "真相揭露靠人物长篇解释，读者只能被动接受。",
        "narrative_purpose": "把关键判断压到一个可触摸的物件上（酒瓶、磁带、痦子），人物只要指出物件，读者自己完成推理，参与感更强。",
        "trigger_conditions": ["存在一个能被指认的物证", "前文已经埋过该物件", "需要在不解释的情况下翻盘"],
        "mechanism": "物件在前期以日常形态出现，不强调；翻盘时人物只说出物件的某个属性差异，真相就被读者自己推出来。作者的叙述量因此大幅减少。",
        "execution_steps": [
            "前期让物件以普通道具出场一次，不加解释",
            "翻盘时只描述物件的属性，不下结论",
            "让被指认者用沉默或失态回应",
            "结论留给读者或下一场",
        ],
        "applicable_scenarios": ["身份揭穿", "悬案收束", "亲子/血缘确认"],
        "contraindications": ["物件没有前置出场，临时拿出会显得作弊"],
        "common_misuse": ["作者替读者把推理说完", "物件太特殊，读者一眼看穿，失去张力"],
        "transferable_variants": ["用胎记/旧伤", "用只有真主人才知道的存放位置"],
        "overuse_effect": "每个谜都用物件解，读者会开始专门找道具，忽略人物。",
        "confidence": "observed",
        "evidence_locations": [
            {"chapter_index": 1, "scene_id": 1, "quote": "唯一的线索是现场留下的酒瓶子，瓶口有 DNA"},
            {"chapter_index": 6, "scene_id": 4, "quote": "我妈说，我爸左胳膊上有个大痦子，你没有。"},
        ],
    },
    {
        "technique_id": "prose-sensory-inversion-impact",
        "technique_name": "感官逆序：先结果后感官",
        "target_department": "prose",
        "layer": "expression",
        "problem_to_solve": "暴力场面按'看到—害怕—反应'顺序写，冲击力被缓冲掉。",
        "narrative_purpose": "把最刺眼的结果放在句首，感官与反应放在后面，制造读者来不及准备的冲击。",
        "trigger_conditions": ["突发的暴力或事故", "叙述者就在现场", "需要短促的节奏"],
        "mechanism": "正常顺序是先因后果；逆序是先给结果的画面（脑浆迸在车上），再补人物的未反应（司机还没反应过来）。读者先被画面击中，再意识到人物还没跟上，落差就是冲击。",
        "execution_steps": [
            "第一句只写结果画面，用具体物象",
            "第二句写旁观者尚未反应",
            "第三句才写身体倒下",
            "整段不超过三句",
        ],
        "applicable_scenarios": ["枪击/车祸", "突然的死亡", "开场第一击"],
        "contraindications": ["需要表现延迟痛苦的长镜头", "叙述者不在场"],
        "common_misuse": ["逆序用得太频繁，读者失去'突然'的感觉", "结果写得太抽象，没有画面"],
        "transferable_variants": ["先写杯子碎在地上，再写手还举着", "先写血滴在鞋面，再写刀"],
        "overuse_effect": "连续逆序会让叙述变得碎片化，读者拼不回时间线。",
        "confidence": "observed",
        "evidence_locations": [
            {"chapter_index": 1, "scene_id": 1, "quote": "砰砰两枪，脑浆子迸的满车都是，司机还没反应过来"},
        ],
    },
    {
        "technique_id": "prose-rumor-as-closing",
        "technique_name": "传闻收尾：用不确定的众声收束",
        "target_department": "prose",
        "layer": "expression",
        "problem_to_solve": "一章结束时把真相说透，读者没有继续读的动力。",
        "narrative_purpose": "用多条互相矛盾的市井传闻代替确定结论，既交代了后果，又把真相留在雾里，形成持续的悬念。",
        "trigger_conditions": ["事件已经发生但细节不可考", "存在民间议论的土壤", "需要为后文留扣"],
        "mechanism": "连续给两三条彼此冲突的说法，都标注'没被证实'，最后用一个比喻把这个悬置状态固定下来。读者记住的是'不确定'本身。",
        "execution_steps": [
            "给两条互相矛盾的数字或说法",
            "明确写出'都没有被证实'",
            "用一个自然意象收束（阴云）",
            "不给出作者倾向",
        ],
        "applicable_scenarios": ["章节收尾", "悬案冷处理", "群像视角的转场"],
        "contraindications": ["读者已经掌握真相的段落", "需要强推进的连载高潮章"],
        "common_misuse": ["传闻写得太具体，等于变相交代真相", "结尾没有意象，只剩信息罗列"],
        "transferable_variants": ["用贴吧帖子/朋友圈传言收尾", "用一段警方通报的模糊措辞"],
        "overuse_effect": "每章都用传闻收尾，读者会认为作者自己也不知道答案。",
        "confidence": "observed",
        "evidence_locations": [
            {"chapter_index": 1, "scene_id": 1, "quote": "这些消息都没被警方证实过，只在小城上空常年飘荡着，像一片阴云。"},
        ],
    },
]


def main() -> None:
    settings = get_settings()
    engine = create_engine(settings.postgres_url())
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "select id, chapter_index from chapters where book_id = :book_id "
                "and chapter_index = any(:indexes)"
            ),
            {"book_id": BOOK_ID, "indexes": sorted({loc["chapter_index"] for card in CARDS
                                                    for loc in card["evidence_locations"]})},
        ).all()
    chapter_ids = {int(row.chapter_index): int(row.id) for row in rows}

    inserted = 0
    for card in CARDS:
        payload = dict(card)
        payload["source_book_id"] = BOOK_ID
        payload["source_version"] = VERSION
        payload["evidence_locations"] = [
            {**loc, "chapter_id": chapter_ids[loc["chapter_index"]]}
            for loc in card["evidence_locations"]
        ]
        card_id = repo.upsert_card(engine, payload)
        inserted += 1
        print(f"OK {payload['technique_id']} -> id={card_id}")
    print(f"seeded {inserted} cards")


if __name__ == "__main__":
    main()
