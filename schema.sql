-- PDF 圖片提取系統 Schema v2
-- 執行方式：psql -U postgres -d edah_sh -f schema.sql
-- 完全 idempotent，可重複執行，不破壞現有資料

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- =============================================
-- faiss_pdf_tasks：任務主表
-- =============================================
CREATE TABLE IF NOT EXISTS faiss_pdf_tasks (
    id              SERIAL PRIMARY KEY,
    task_id         VARCHAR(128) NOT NULL UNIQUE,
    original_name   TEXT         NOT NULL,
    pdf_data        BYTEA,
    pdf_mime        VARCHAR(64)  DEFAULT 'application/pdf',
    status          VARCHAR(20)  NOT NULL DEFAULT 'pending',
    total_extracted INTEGER      NOT NULL DEFAULT 0,
    error_message   TEXT,
    campus          VARCHAR(64),
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- 補欄位（舊表升級用）
ALTER TABLE faiss_pdf_tasks ADD COLUMN IF NOT EXISTS pdf_data        BYTEA;
ALTER TABLE faiss_pdf_tasks ADD COLUMN IF NOT EXISTS pdf_mime        VARCHAR(64) DEFAULT 'application/pdf';
ALTER TABLE faiss_pdf_tasks ADD COLUMN IF NOT EXISTS total_extracted INTEGER     NOT NULL DEFAULT 0;
ALTER TABLE faiss_pdf_tasks ADD COLUMN IF NOT EXISTS error_message   TEXT;
ALTER TABLE faiss_pdf_tasks ADD COLUMN IF NOT EXISTS campus          VARCHAR(64);
ALTER TABLE faiss_pdf_tasks ADD COLUMN IF NOT EXISTS updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW();

-- 確保 status check constraint（先移除舊的再加新的）
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.table_constraints
        WHERE table_name='faiss_pdf_tasks' AND constraint_name='faiss_pdf_tasks_status_check'
    ) THEN
        ALTER TABLE faiss_pdf_tasks ADD CONSTRAINT faiss_pdf_tasks_status_check
            CHECK (status IN ('pending','processing','done','failed'));
    END IF;
END $$;

-- =============================================
-- faiss_extracted_figures
-- =============================================
CREATE TABLE IF NOT EXISTS faiss_extracted_figures (
    id          SERIAL       PRIMARY KEY,
    task_id     VARCHAR(128) NOT NULL REFERENCES faiss_pdf_tasks(task_id) ON DELETE CASCADE,
    figure_id   VARCHAR(64)  NOT NULL,
    page        INTEGER      NOT NULL,
    filename    TEXT         NOT NULL,
    image_data  BYTEA        NOT NULL,
    image_mime  VARCHAR(64)  NOT NULL DEFAULT 'image/png',
    distance    NUMERIC(8,2),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

ALTER TABLE faiss_extracted_figures ADD COLUMN IF NOT EXISTS image_mime VARCHAR(64) NOT NULL DEFAULT 'image/png';
ALTER TABLE faiss_extracted_figures ADD COLUMN IF NOT EXISTS distance   NUMERIC(8,2);

CREATE INDEX IF NOT EXISTS idx_figures_task_id ON faiss_extracted_figures(task_id);

-- =============================================
-- faiss_user_logs
-- =============================================
CREATE TABLE IF NOT EXISTS faiss_user_logs (
    id          SERIAL       PRIMARY KEY,
    user_id     VARCHAR(128),
    action      VARCHAR(64)  NOT NULL,
    project     VARCHAR(64),
    details     JSONB,
    ip_address  INET,
    success     BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_logs_user_id ON faiss_user_logs(user_id);
CREATE INDEX IF NOT EXISTS idx_logs_action  ON faiss_user_logs(action);
CREATE INDEX IF NOT EXISTS idx_logs_created ON faiss_user_logs(created_at DESC);

-- =============================================
-- updated_at 自動更新 trigger
-- =============================================
CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_tasks_updated_at ON faiss_pdf_tasks;
CREATE TRIGGER trg_tasks_updated_at
    BEFORE UPDATE ON faiss_pdf_tasks
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DO $$ BEGIN
    RAISE NOTICE '✅ Schema 初始化完成';
END $$;
