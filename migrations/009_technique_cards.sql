-- V2.0 第 7 层：可独立检索的技法卡。
-- 一张卡 = 一条抽象写作机制，带可校验的原文位置；不存大段可复制原文。

CREATE TABLE IF NOT EXISTS technique_cards (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    technique_id TEXT NOT NULL UNIQUE,
    technique_name TEXT NOT NULL,
    target_department TEXT NOT NULL
        CHECK (target_department IN ('plot', 'character', 'director', 'prose')),
    layer TEXT NOT NULL DEFAULT 'mechanism',
    source_book_id BIGINT REFERENCES books(id) ON DELETE SET NULL,
    source_version INTEGER,
    evidence_locations JSONB NOT NULL DEFAULT '[]'::jsonb,
    problem_to_solve TEXT NOT NULL DEFAULT '',
    narrative_purpose TEXT NOT NULL DEFAULT '',
    trigger_conditions JSONB NOT NULL DEFAULT '[]'::jsonb,
    mechanism TEXT NOT NULL DEFAULT '',
    execution_steps JSONB NOT NULL DEFAULT '[]'::jsonb,
    applicable_scenarios JSONB NOT NULL DEFAULT '[]'::jsonb,
    contraindications JSONB NOT NULL DEFAULT '[]'::jsonb,
    common_misuse JSONB NOT NULL DEFAULT '[]'::jsonb,
    transferable_variants JSONB NOT NULL DEFAULT '[]'::jsonb,
    overuse_effect TEXT NOT NULL DEFAULT '',
    confidence TEXT NOT NULL DEFAULT 'observed'
        CHECK (confidence IN ('observed', 'inferred')),
    validation_status TEXT NOT NULL DEFAULT 'draft'
        CHECK (validation_status IN ('draft', 'verified', 'limited', 'rejected')),
    validation_note TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_technique_cards_department
    ON technique_cards (target_department, validation_status);
CREATE INDEX IF NOT EXISTS idx_technique_cards_book
    ON technique_cards (source_book_id);
CREATE INDEX IF NOT EXISTS idx_technique_cards_name
    ON technique_cards (technique_name);
