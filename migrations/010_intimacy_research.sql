-- V3.0 · 成人亲密性爱系（Adult Intimacy Track）
-- 目的：给"武戏"建立与文戏同等级、甚至更深的独立研究对象。
-- 设计要点：
--   1) 场景标签与技法分类分开管理，多标签共存；
--   2) 十二条研究轨道一次落库，允许部分轨道为空（不逼模型填空凑数）；
--   3) 证据独立记录，露骨原文只存引用标识与必要短引，不整段复制；
--   4) 与 technique_cards 打通：source_type 区分 manual / model / merged / revised。

-- ---------------------------------------------------------------- 场景标签
ALTER TABLE scenes
    ADD COLUMN IF NOT EXISTS intimacy_flags TEXT[] NOT NULL DEFAULT '{}';

CREATE TABLE IF NOT EXISTS intimacy_profiles (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    book_id             BIGINT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    scene_id            BIGINT REFERENCES scenes(id) ON DELETE CASCADE,
    chapter_start_index INTEGER NOT NULL DEFAULT 0,
    chapter_end_index   INTEGER NOT NULL DEFAULT 0,

    -- 分类：intimacy_tension / foreplay / main / afterglow / interrupt ...
    intimacy_types      TEXT[] NOT NULL DEFAULT '{}',
    -- 露骨度 1-5，仅作研究分层，不作过滤门槛
    explicitness        SMALLINT NOT NULL DEFAULT 0
        CHECK (explicitness BETWEEN 0 AND 5),
    -- 场景体量，用于计算密度指标
    char_count          INTEGER NOT NULL DEFAULT 0,

    -- 十二条轨道（缺省允许为空对象，不允许编造）
    tracks              JSONB NOT NULL DEFAULT '{}'::jsonb,
    -- 本篇发现的写法列表（候选技法，未入库前都在这里）
    devices             JSONB NOT NULL DEFAULT '[]'::jsonb,
    -- 证据：{chapter_id, scene_id, quote, track}，由 repo 校验真实性
    evidence            JSONB NOT NULL DEFAULT '[]'::jsonb,
    -- 程序算出来的密度/节奏数字，与模型判断分开
    metrics             JSONB NOT NULL DEFAULT '{}'::jsonb,

    source_type         TEXT NOT NULL DEFAULT 'model'
        CHECK (source_type IN ('manual', 'model', 'merged', 'revised')),
    source_model        TEXT NOT NULL DEFAULT '',
    prompt_version      TEXT NOT NULL DEFAULT '',
    content_hash        TEXT NOT NULL DEFAULT '',
    status              TEXT NOT NULL DEFAULT 'ready'
        CHECK (status IN ('pending', 'running', 'ready', 'failed', 'stale')),

    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (scene_id, content_hash)
);

CREATE INDEX IF NOT EXISTS idx_intimacy_profiles_book
    ON intimacy_profiles (book_id, status);
CREATE INDEX IF NOT EXISTS idx_intimacy_profiles_scene
    ON intimacy_profiles (scene_id);

-- ------------------------------------------------------- 技法卡补齐来源字段
ALTER TABLE technique_cards
    ADD COLUMN IF NOT EXISTS mechanism_id TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS scene_types TEXT[] NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS source_type TEXT NOT NULL DEFAULT 'manual'
        CHECK (source_type IN ('manual', 'model', 'merged', 'revised')),
    ADD COLUMN IF NOT EXISTS source_book_ids BIGINT[] NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS source_model TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS prompt_version TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS distillation_run_id BIGINT,
    ADD COLUMN IF NOT EXISTS observed_facts JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS inferred_effects JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS inference_confidence TEXT NOT NULL DEFAULT 'observed'
        CHECK (inference_confidence IN ('observed', 'derived', 'inferred')),
    ADD COLUMN IF NOT EXISTS counterexamples JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS validation_scope JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS supersedes_version INTEGER;

-- 既有 10 张卡是人工整理，必须显式标记，避免被当成自动蒸馏成果
UPDATE technique_cards
   SET source_type = 'manual'
 WHERE source_type = 'manual' AND mechanism_id = '';

-- 部门枚举增加 intimacy（与 director / character / prose / plot 并列）
ALTER TABLE technique_cards DROP CONSTRAINT IF EXISTS technique_cards_target_department_check;
ALTER TABLE technique_cards
    ADD CONSTRAINT technique_cards_target_department_check
    CHECK (target_department IN ('plot', 'character', 'director', 'prose', 'intimacy'));

CREATE INDEX IF NOT EXISTS idx_technique_cards_scene_types
    ON technique_cards USING GIN (scene_types);
CREATE INDEX IF NOT EXISTS idx_technique_cards_mechanism
    ON technique_cards (mechanism_id);
