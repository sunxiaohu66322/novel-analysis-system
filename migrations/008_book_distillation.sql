-- Book-level distillation: whole-novel writing-craft extraction.
-- Kept in its own table so books.status keeps its existing semantics.

CREATE TABLE IF NOT EXISTS book_distillations (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    book_id BIGINT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'ready', 'failed')),
    stage TEXT,
    progress_current INTEGER NOT NULL DEFAULT 0,
    progress_total INTEGER NOT NULL DEFAULT 0,
    fingerprint JSONB,
    chapter_profiles JSONB,
    characters JSONB,
    relations JSONB,
    structure JSONB,
    techniques JSONB,
    recipe JSONB,
    report_md TEXT,
    model TEXT,
    prompt_version TEXT,
    error_message TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    CONSTRAINT uq_book_distillation UNIQUE (book_id, version)
);

CREATE INDEX IF NOT EXISTS idx_book_distillations_book
    ON book_distillations (book_id, version DESC);
