-- 一条流水线跑到底：导入 → 索引 → 蒸馏 → 亲密戏研究
ALTER TABLE books ADD COLUMN IF NOT EXISTS auto_pipeline BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE books ADD COLUMN IF NOT EXISTS pipeline_note TEXT NOT NULL DEFAULT '';
ALTER TABLE books ADD COLUMN IF NOT EXISTS pipeline_updated_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_books_auto_pipeline
    ON books (auto_pipeline) WHERE auto_pipeline;
