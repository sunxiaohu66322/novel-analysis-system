-- V1.0 长篇文学分析（longform）——独立于原有观察 / 蒸馏状态机。
-- 只新增表，不改动 books / chapters / scenes / book_distillations 的任何列。

CREATE TABLE IF NOT EXISTS longform_runs (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    book_id BIGINT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    source_hash TEXT NOT NULL,
    source_path TEXT NOT NULL DEFAULT '',
    line_source TEXT NOT NULL DEFAULT 'source_file',
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','running','paused','completed','failed','cancelled')),
    stage TEXT NOT NULL DEFAULT 'split',
    model TEXT NOT NULL DEFAULT '',
    model_fingerprint TEXT NOT NULL DEFAULT '',
    prompt_version TEXT NOT NULL DEFAULT 'longform-v1',
    ctx_size INTEGER NOT NULL DEFAULT 0,
    max_input_tokens INTEGER NOT NULL DEFAULT 4096,
    max_output_tokens INTEGER NOT NULL DEFAULT 2000,
    safety_margin DOUBLE PRECISION NOT NULL DEFAULT 0.15,
    temperature DOUBLE PRECISION NOT NULL DEFAULT 0.25,
    total_batches INTEGER NOT NULL DEFAULT 0,
    completed_batches INTEGER NOT NULL DEFAULT 0,
    failed_batches INTEGER NOT NULL DEFAULT 0,
    processed_tokens BIGINT NOT NULL DEFAULT 0,
    output_tokens BIGINT NOT NULL DEFAULT 0,
    elapsed_ms BIGINT NOT NULL DEFAULT 0,
    coverage DOUBLE PRECISION NOT NULL DEFAULT 0,
    stats JSONB NOT NULL DEFAULT '{}'::jsonb,
    error TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_longform_runs_book ON longform_runs (book_id, created_at DESC);

CREATE TABLE IF NOT EXISTS longform_batches (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id BIGINT NOT NULL REFERENCES longform_runs(id) ON DELETE CASCADE,
    batch_index INTEGER NOT NULL,
    chapter_start INTEGER NOT NULL DEFAULT 0,
    chapter_end INTEGER NOT NULL DEFAULT 0,
    start_line INTEGER NOT NULL DEFAULT 0,
    end_line INTEGER NOT NULL DEFAULT 0,
    token_count INTEGER NOT NULL DEFAULT 0,
    char_count INTEGER NOT NULL DEFAULT 0,
    prompt_version TEXT NOT NULL DEFAULT 'longform-v1',
    model_fingerprint TEXT NOT NULL DEFAULT '',
    input_hash TEXT NOT NULL DEFAULT '',
    cache_key TEXT NOT NULL DEFAULT '',
    split_reason TEXT NOT NULL DEFAULT 'chapter_pack',
    shrink_level INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','running','completed','failed','skipped')),
    attempts INTEGER NOT NULL DEFAULT 0,
    result JSONB,
    error TEXT NOT NULL DEFAULT '',
    elapsed_ms BIGINT NOT NULL DEFAULT 0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    tokens_per_sec DOUBLE PRECISION NOT NULL DEFAULT 0,
    body TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    CONSTRAINT uq_longform_batch UNIQUE (run_id, batch_index)
);
CREATE INDEX IF NOT EXISTS idx_longform_batches_run ON longform_batches (run_id, batch_index);
CREATE INDEX IF NOT EXISTS idx_longform_batches_cache ON longform_batches (cache_key, status);

CREATE TABLE IF NOT EXISTS longform_summaries (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id BIGINT NOT NULL REFERENCES longform_runs(id) ON DELETE CASCADE,
    level INTEGER NOT NULL CHECK (level IN (2,3)),
    group_index INTEGER NOT NULL DEFAULT 0,
    chapter_start INTEGER NOT NULL DEFAULT 0,
    chapter_end INTEGER NOT NULL DEFAULT 0,
    batch_start INTEGER NOT NULL DEFAULT 0,
    batch_end INTEGER NOT NULL DEFAULT 0,
    input_hash TEXT NOT NULL DEFAULT '',
    prompt_version TEXT NOT NULL DEFAULT 'longform-v1',
    model_fingerprint TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','running','completed','failed')),
    result JSONB,
    error TEXT NOT NULL DEFAULT '',
    elapsed_ms BIGINT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_longform_summary UNIQUE (run_id, level, group_index)
);
CREATE INDEX IF NOT EXISTS idx_longform_summaries_run ON longform_summaries (run_id, level, group_index);