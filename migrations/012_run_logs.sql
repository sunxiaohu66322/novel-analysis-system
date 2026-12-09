-- 运行日志：把每个阶段、每次模型调用都落库，页面直接看
CREATE TABLE IF NOT EXISTS run_logs (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    book_id     BIGINT,
    job_id      BIGINT,
    stage       TEXT NOT NULL DEFAULT '',
    level       TEXT NOT NULL DEFAULT 'info'
        CHECK (level IN ('debug', 'info', 'warn', 'error')),
    message     TEXT NOT NULL,
    detail      JSONB NOT NULL DEFAULT '{}'::jsonb,
    elapsed_ms  INTEGER NOT NULL DEFAULT 0,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_run_logs_book_time
    ON run_logs (book_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_run_logs_level_time
    ON run_logs (level, created_at DESC);
