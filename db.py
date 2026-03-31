# -*- coding: utf-8 -*-
"""
db.py — 資料庫存取層（DBHandler）v2
圖片二進位直接存入 PostgreSQL BYTEA，不使用磁碟資料夾。

改進項目：
  - 啟動時自動執行 schema（auto_setup）
  - 連線重試機制
  - 新增 search_tasks / get_task_stats
  - get_all_tasks 支援分頁
  - 所有異常均正確 rollback
"""

import os
import json
import logging
import time
from typing import Optional

import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────
# 連線設定（從 .env 讀取）
# ──────────────────────────────────────────────
DB_CONFIG = {
    "dbname":   os.getenv("DB_NAME",     "pdf_extractor"),
    "user":     os.getenv("DB_USER",     "postgres"),
    "password": os.getenv("DB_PASSWORD", ""),
    "host":     os.getenv("DB_HOST",     "localhost"),
    "port":     int(os.getenv("DB_PORT", "5432")),
    "sslmode":  os.getenv("DB_SSLMODE",  "disable"),
}


class DBHandler:
    """PostgreSQL 存取層，支援 context manager。"""

    def __init__(self, config: dict = None):
        self.config = config or DB_CONFIG
        self.conn: Optional[psycopg2.extensions.connection] = None

    # ── Context Manager ───────────────────────
    def __enter__(self) -> "DBHandler":
        retries = 3
        for attempt in range(retries):
            try:
                self.conn = psycopg2.connect(
                    host=self.config["host"],
                    dbname=self.config["dbname"],
                    user=self.config["user"],
                    password=self.config["password"],
                    port=self.config["port"],
                    sslmode=self.config.get("sslmode", "disable"),
                    connect_timeout=10,
                )
                self.conn.autocommit = False
                return self
            except psycopg2.OperationalError as e:
                if attempt < retries - 1:
                    logger.warning(f"DB 連線失敗（第{attempt+1}次），1 秒後重試: {e}")
                    time.sleep(1)
                else:
                    logger.error(f"無法連接到資料庫 '{self.config['dbname']}': {e}")
                    raise

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.conn:
            if exc_type:
                self.conn.rollback()
            self.conn.close()

    # ── 初始化 Schema ─────────────────────────
    def setup_database(self):
        """從 schema.sql 建立資料表（idempotent）"""
        sql_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")
        if not os.path.exists(sql_path):
            raise FileNotFoundError(f"找不到 schema.sql: {sql_path}")
        with open(sql_path, "r", encoding="utf-8") as f:
            sql_script = f.read()
        try:
            with self.conn.cursor() as cur:
                cur.execute(sql_script)
            self.conn.commit()
            logger.info("schema.sql 執行成功")
        except Exception as e:
            self.conn.rollback()
            logger.error(f"執行 schema.sql 失敗: {e}")
            raise

    def ping(self) -> bool:
        """測試連線是否正常"""
        try:
            with self.conn.cursor() as cur:
                cur.execute("SELECT 1")
            return True
        except Exception:
            return False

    # ─────────────────────────────────────────
    # User Logging
    # ─────────────────────────────────────────
    def create_log(
        self,
        action: str,
        project: str = None,
        user_id: str = None,
        details: dict = None,
        ip_address: str = None,
        success: bool = True,
    ) -> bool:
        """新增一筆使用者操作日誌"""
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO faiss_user_logs (user_id, action, details, ip_address, project, success)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        user_id,
                        action,
                        json.dumps(details, default=str) if details else None,
                        ip_address,
                        project,
                        success,
                    ),
                )
            self.conn.commit()
            return True
        except psycopg2.Error as e:
            self.conn.rollback()
            logger.error(f"新增日誌失敗: {e}")
            return False

    # ─────────────────────────────────────────
    # PDF Tasks
    # ─────────────────────────────────────────
    def create_task(
        self,
        task_id: str,
        original_name: str,
        pdf_data: bytes = None,
        campus: str = None,
    ) -> Optional[str]:
        """建立一筆新任務，回傳 task_id 或 None"""
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO faiss_pdf_tasks (task_id, original_name, pdf_data, status, campus)
                    VALUES (%s, %s, %s, 'processing', %s)
                    ON CONFLICT (task_id) DO NOTHING
                    RETURNING task_id
                    """,
                    (
                        task_id,
                        original_name,
                        psycopg2.Binary(pdf_data) if pdf_data else None,
                        campus,
                    ),
                )
                row = cur.fetchone()
                if not row:
                    self.conn.rollback()
                    return None
            self.conn.commit()
            return row[0]
        except Exception as e:
            self.conn.rollback()
            logger.error(f"建立任務失敗: {e}")
            return None

    def finish_task(
        self,
        task_id: str,
        total_extracted: int,
        error_message: str = None,
    ) -> bool:
        """將任務標記為完成（或失敗）"""
        status = "failed" if error_message else "done"
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE faiss_pdf_tasks
                    SET status = %s, total_extracted = %s, error_message = %s
                    WHERE task_id = %s
                    RETURNING task_id
                    """,
                    (status, total_extracted, error_message, task_id),
                )
                if not cur.fetchone():
                    self.conn.rollback()
                    return False
            self.conn.commit()
            return True
        except Exception as e:
            self.conn.rollback()
            logger.error(f"更新任務狀態失敗: {e}")
            return False

    def get_task(self, task_id: str) -> Optional[dict]:
        """依 task_id 取得任務詳情（不含圖片二進位）"""
        try:
            with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT id, task_id, original_name, status,
                           total_extracted, error_message, campus,
                           TO_CHAR(created_at, 'YYYY-MM-DD HH24:MI:SS') AS created_at,
                           TO_CHAR(updated_at, 'YYYY-MM-DD HH24:MI:SS') AS updated_at
                    FROM faiss_pdf_tasks
                    WHERE task_id = %s
                    """,
                    (task_id,),
                )
                row = cur.fetchone()
                return dict(row) if row else None
        except Exception as e:
            logger.error(f"取得任務失敗: {e}")
            return None

    def get_all_tasks(
        self,
        campus: str = None,
        status: str = None,
        search: str = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Optional[list]:
        """
        取得任務清單（含 figures 子陣列）
        支援：campus / status 篩選、original_name 關鍵字搜尋、分頁
        """
        try:
            with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                sql = """
                    SELECT t.id, t.task_id, t.original_name, t.status,
                           t.total_extracted, t.error_message, t.campus,
                           TO_CHAR(t.created_at, 'YYYY-MM-DD HH24:MI:SS') AS created_at,
                           COALESCE(
                               JSON_AGG(
                                   JSON_BUILD_OBJECT(
                                       'id',        f.id,
                                       'figure_id', f.figure_id,
                                       'page',      f.page,
                                       'filename',  f.filename,
                                       'distance',  f.distance
                                   ) ORDER BY f.page, f.figure_id
                               ) FILTER (WHERE f.id IS NOT NULL),
                               '[]'
                           ) AS figures
                    FROM faiss_pdf_tasks t
                    LEFT JOIN faiss_extracted_figures f ON f.task_id = t.task_id
                    WHERE 1=1
                """
                params = []
                if campus:
                    sql += " AND t.campus = %s"
                    params.append(campus)
                if status:
                    sql += " AND t.status = %s"
                    params.append(status)
                if search:
                    sql += " AND t.original_name ILIKE %s"
                    params.append(f"%{search}%")
                sql += " GROUP BY t.id ORDER BY t.created_at DESC LIMIT %s OFFSET %s"
                params.extend([limit, offset])

                cur.execute(sql, tuple(params))
                result = []
                for row in cur.fetchall():
                    d = dict(row)
                    if isinstance(d.get("figures"), str):
                        d["figures"] = json.loads(d["figures"])
                    result.append(d)
                return result
        except Exception as e:
            logger.error(f"取得任務清單失敗: {e}")
            return None

    def count_tasks(
        self,
        campus: str = None,
        status: str = None,
        search: str = None,
    ) -> int:
        """取得任務總數（配合分頁使用）"""
        try:
            with self.conn.cursor() as cur:
                sql = "SELECT COUNT(*) FROM faiss_pdf_tasks WHERE 1=1"
                params = []
                if campus:
                    sql += " AND campus = %s"
                    params.append(campus)
                if status:
                    sql += " AND status = %s"
                    params.append(status)
                if search:
                    sql += " AND original_name ILIKE %s"
                    params.append(f"%{search}%")
                cur.execute(sql, tuple(params))
                return cur.fetchone()[0]
        except Exception as e:
            logger.error(f"計算任務數量失敗: {e}")
            return 0

    def delete_task(self, task_id: str) -> bool:
        """刪除任務（CASCADE 會一起刪除 faiss_extracted_figures ）"""
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM faiss_pdf_tasks WHERE task_id = %s RETURNING task_id",
                    (task_id,),
                )
                if not cur.fetchone():
                    self.conn.rollback()
                    logger.warning(f"找不到任務: {task_id}")
                    return False
            self.conn.commit()
            return True
        except Exception as e:
            self.conn.rollback()
            logger.error(f"刪除任務失敗: {e}")
            return False

    # ─────────────────────────────────────────
    # Extracted Figures
    # ─────────────────────────────────────────
    def insert_figures(self, task_id: str, figures: list) -> bool:
        """批次寫入提取結果（含圖片二進位）"""
        if not figures:
            return True
        try:
            rows = [
                (
                    task_id,
                    f["figure_id"],
                    f["page"],
                    f["filename"],
                    psycopg2.Binary(f["image_bytes"]),
                    f.get("image_mime", "image/png"),
                    f.get("distance"),
                )
                for f in figures
            ]
            with self.conn.cursor() as cur:
                psycopg2.extras.execute_values(
                    cur,
                    """
                    INSERT INTO faiss_extracted_figures 
                        (task_id, figure_id, page, filename, image_data, image_mime, distance)
                    VALUES %s
                    """,
                    rows,
                    page_size=50,
                )
            self.conn.commit()
            return True
        except Exception as e:
            self.conn.rollback()
            logger.error(f"批次寫入圖片失敗: {e}")
            return False

    def get_figures_by_task(self, task_id: str) -> Optional[list]:
        """取得某任務的所有圖片 metadata（不含二進位）"""
        try:
            with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT id, figure_id, page, filename, image_mime, distance,
                           TO_CHAR(created_at, 'YYYY-MM-DD HH24:MI:SS') AS created_at
                    FROM faiss_extracted_figures 
                    WHERE task_id = %s
                    ORDER BY page ASC, figure_id ASC
                    """,
                    (task_id,),
                )
                return [dict(r) for r in cur.fetchall()]
        except Exception as e:
            logger.error(f"取得圖片 metadata 失敗: {e}")
            return None

    def get_figure_image(self, figure_id: int) -> Optional[tuple]:
        """
        依圖片 DB id 取得二進位資料。
        回傳 (image_bytes: bytes, mime_type: str) 或 None。
        """
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    "SELECT image_data, image_mime FROM faiss_extracted_figures  WHERE id = %s",
                    (figure_id,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                return bytes(row[0]), row[1]
        except Exception as e:
            logger.error(f"取得圖片二進位失敗: {e}")
            return None

    def delete_figure(self, figure_id: int) -> bool:
        """刪除單筆圖片記錄"""
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM faiss_extracted_figures  WHERE id = %s RETURNING id",
                    (figure_id,),
                )
                if not cur.fetchone():
                    self.conn.rollback()
                    return False
            self.conn.commit()
            return True
        except Exception as e:
            self.conn.rollback()
            logger.error(f"刪除圖片失敗: {e}")
            return False

    # ─────────────────────────────────────────
    # 統計 / Dashboard
    # ─────────────────────────────────────────
    def get_stats(self) -> Optional[dict]:
        """取得系統整體統計"""
        try:
            with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("""
                    SELECT
                        COUNT(*)                                            AS total_tasks,
                        COUNT(*) FILTER (WHERE status = 'done')            AS done_tasks,
                        COUNT(*) FILTER (WHERE status = 'failed')          AS failed_tasks,
                        COUNT(*) FILTER (WHERE status = 'processing')      AS processing_tasks,
                        COALESCE(SUM(total_extracted), 0)                  AS total_figures,
                        TO_CHAR(MAX(created_at), 'YYYY-MM-DD HH24:MI:SS') AS last_upload
                    FROM faiss_pdf_tasks
                """)
                return dict(cur.fetchone())
        except Exception as e:
            logger.error(f"取得統計資料失敗: {e}")
            return None



    def get_user_logs(self, project=None, search=None, limit=50, offset=0):
        sql = """
            SELECT action_time, input_details, output_details, project
            FROM public.user_logs
            WHERE 1=1
        """
        params = []

        if project:
            sql += " AND project = %s"
            params.append(project)

        if search:
            sql += """
                AND (
                    COALESCE(input_details::text, '') ILIKE %s
                    OR COALESCE(output_details::text, '') ILIKE %s
                )
            """
            keyword = f"%{search}%"
            params.extend([keyword, keyword])

        sql += """
            ORDER BY action_time DESC
            LIMIT %s OFFSET %s
        """
        params.extend([limit, offset])

        with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cursor:
            cursor.execute(sql, params)
            rows = cursor.fetchall()

        result = []
        for row in rows:
            result.append({
                "action_time": row["action_time"].isoformat() if row["action_time"] else None,
                "input_details": row["input_details"],
                "output_details": row["output_details"],
                "project": row["project"],
            })

        return result

    def count_user_logs(self, project=None, search=None):
        sql = """
            SELECT COUNT(*) AS total
            FROM public.user_logs
            WHERE 1=1
        """
        params = []

        if project:
            sql += " AND project = %s"
            params.append(project)

        if search:
            sql += """
                AND (
                    COALESCE(input_details::text, '') ILIKE %s
                    OR COALESCE(output_details::text, '') ILIKE %s
                )
            """
            keyword = f"%{search}%"
            params.extend([keyword, keyword])

        with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cursor:
            cursor.execute(sql, params)
            row = cursor.fetchone()

        return row["total"] if row else 0



    def get_distinct_projects(self):
        sql = """
            SELECT DISTINCT TRIM(project) AS project
            FROM public.user_logs
            WHERE project IS NOT NULL
            AND TRIM(project) <> ''
            ORDER BY TRIM(project) ASC
        """

        with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cursor:
            cursor.execute(sql)
            rows = cursor.fetchall()

        return [row["project"] for row in rows if row["project"]]