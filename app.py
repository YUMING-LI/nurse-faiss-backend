# -*- coding: utf-8 -*-
"""
PDF 圖片提取後端 API v2
執行：
    pip install flask flask-cors pymupdf pdfplumber psycopg2-binary python-dotenv waitress
    python app.py
"""

from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
import fitz
import pdfplumber
import re
import os
import uuid
import zipfile
import io
import logging
from pathlib import Path
from datetime import datetime
from functools import wraps

from db import DBHandler

# ─────────────────────────────────────────────
# 初始化
# ─────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024  # 100MB

_allowed_origins = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]
CORS(app, resources={r"/api/*": {"origins": _allowed_origins or "*"}})

# ─────────────────────────────────────────────
# 啟動時自動建表（省去手動 /api/setup）
# ─────────────────────────────────────────────
def auto_setup():
    try:
        with DBHandler() as db:
            db.setup_database()
        logger.info("✅ 資料庫 Schema 就緒")
    except Exception as e:
        logger.error(f"⚠️  資料庫初始化失敗（應用仍會啟動，請確認 DB 連線）: {e}")

auto_setup()

# ─────────────────────────────────────────────
# PDF 提取邏輯
# ─────────────────────────────────────────────
FIG_RE = re.compile(
    r"圖\s*((?:[一二三四五六七八九十百零]+)|(?:\d+(?:-\d+)?))"
)
INLINE_HINT_RE     = re.compile(r"(如|見|參照|參閱|依|詳見)\s*圖")
CAPTION_BRACKET_RE = re.compile(r"[（(]\s*圖\s*([一二三四五六七八九十百零]+|\d+(?:-\d+)?)\s*[)）]")
MAX_Y_DIST = 160


def center(b):
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def safe_name(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", s).strip()


def is_caption_word(raw_text: str) -> bool:
    t = (raw_text or "").strip()
    if INLINE_HINT_RE.search(t):
        return False
    if CAPTION_BRACKET_RE.search(t):
        return True
    t2 = t.replace(" ", "")
    m = FIG_RE.fullmatch(t2)
    if m and len(t2) <= 6:
        return True
    return False


def normalize_fig_token(raw_text: str):
    if not raw_text:
        return None
    m = FIG_RE.search(raw_text)
    if not m:
        return None
    return m.group(0).replace(" ", "")


def extract_figures(plumber_page):
    figures_caption = []
    figures_inline  = []
    for w in plumber_page.extract_words(use_text_flow=True) or []:
        raw_text  = w.get("text", "")
        fig_token = normalize_fig_token(raw_text)
        if not fig_token:
            continue
        item = {
            "figure_id": fig_token,
            "bbox":      [w["x0"], w["top"], w["x1"], w["bottom"]],
            "raw_text":  raw_text,
        }
        if is_caption_word(raw_text):
            figures_caption.append(item)
        else:
            figures_inline.append(item)
    return figures_caption, figures_inline


def process_pdf(pdf_bytes: bytes) -> list:
    """處理 PDF 二進位，回傳提取結果列表（純記憶體，不寫磁碟）"""
    results = []
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")

    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            for page_idx, page in enumerate(doc):
                plumber_page       = pdf.pages[page_idx]
                figures_caption, _ = extract_figures(plumber_page)
                figures            = figures_caption

                if not figures:
                    continue

                images = []
                for img in page.get_images(full=True):
                    xref  = img[0]
                    rects = page.get_image_rects(xref)
                    if not rects:
                        continue
                    best, best_area = None, -1
                    for r in rects:
                        area = (r.x1 - r.x0) * (r.y1 - r.y0)
                        if area > best_area:
                            best_area, best = area, r
                    if best:
                        images.append({
                            "xref": xref,
                            "bbox": [best.x0, best.y0, best.x1, best.y1],
                            "area": best_area,
                        })

                if not images:
                    continue

                pairs = []
                for f in figures:
                    _, fy = center(f["bbox"])
                    for i in images:
                        _, iy = center(i["bbox"])
                        dist  = abs(fy - iy)
                        dist *= 0.6 if fy > iy else 1.3
                        pairs.append((dist, f, i))
                pairs.sort(key=lambda x: x[0])

                used_fig, used_img = set(), set()
                best_for_fig = {}

                for dist, f, i in pairs:
                    if dist > MAX_Y_DIST:
                        continue
                    fid = f["figure_id"]
                    if fid in used_fig or i["xref"] in used_img:
                        continue
                    if fid not in best_for_fig:
                        best_for_fig[fid] = (dist, f, i)
                    else:
                        prev_dist, _, prev_i = best_for_fig[fid]
                        if dist < prev_dist or (abs(dist - prev_dist) < 1e-6 and i["area"] > prev_i["area"]):
                            best_for_fig[fid] = (dist, f, i)
                    used_fig.add(fid)
                    used_img.add(i["xref"])

                for fid, (dist, f, i) in best_for_fig.items():
                    pix = fitz.Pixmap(doc, i["xref"])
                    try:
                        if pix.n > 4:
                            pix2 = fitz.Pixmap(fitz.csRGB, pix)
                            pix = None
                            pix = pix2
                        image_bytes = pix.tobytes("png")
                    finally:
                        pix = None

                    results.append({
                        "figure_id":   fid,
                        "page":        page_idx + 1,
                        "filename":    f"{safe_name(fid)}.png",
                        "image_bytes": image_bytes,
                        "image_mime":  "image/png",
                        "distance":    round(dist, 1),
                    })
    finally:
        doc.close()

    return results


# ─────────────────────────────────────────────
# 輔助函式
# ─────────────────────────────────────────────
def get_ip() -> str:
    return (
        request.headers.get("X-Real-IP")
        or request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        or request.remote_addr
        or "unknown"
    )


def api_error(msg: str, code: int = 400):
    return jsonify({"error": msg}), code


# ─────────────────────────────────────────────
# API 路由
# ─────────────────────────────────────────────

@app.route("/api/health", methods=["GET"])
def health():
    """服務 & 資料庫健康檢查"""
    db_ok = False
    db_msg = "disconnected"
    try:
        with DBHandler() as db:
            db_ok  = db.ping()
            db_msg = "connected" if db_ok else "ping failed"
    except Exception as e:
        db_msg = str(e)[:80]

    return jsonify({
        "status": "ok",
        "db":     db_msg,
        "time":   datetime.now().isoformat(),
    }), 200


@app.route("/api/setup", methods=["POST"])
def setup():
    """手動重新建表（限本機）"""
    if get_ip() not in ("127.0.0.1", "::1", "localhost"):
        return api_error("僅限本機執行", 403)
    try:
        with DBHandler() as db:
            db.setup_database()
        return jsonify({"message": "資料庫初始化完成"})
    except Exception as e:
        return api_error(str(e), 500)


@app.route("/api/upload", methods=["POST"])
def upload_pdf():
    """上傳 PDF → 提取圖片 → 寫入資料庫"""
    if "file" not in request.files:
        return api_error("沒有收到檔案")
    file = request.files["file"]
    if not file.filename.lower().endswith(".pdf"):
        return api_error("只接受 PDF 檔案")

    campus    = request.form.get("campus", "").strip() or None
    pdf_bytes = file.read()
    if len(pdf_bytes) == 0:
        return api_error("檔案為空")

    task_id   = str(uuid.uuid4())[:8]
    pdf_stem  = safe_name(Path(file.filename).stem)
    task_name = f"{pdf_stem}_{task_id}"

    with DBHandler() as db:
        if not db.create_task(
            task_id       = task_name,
            original_name = file.filename,
            pdf_data      = pdf_bytes,
            campus        = campus,
        ):
            return api_error("建立任務失敗", 500)

        try:
            figures = process_pdf(pdf_bytes)
            db.insert_figures(task_name, figures)
            db.finish_task(task_name, total_extracted=len(figures))
            db.create_log(
                action="upload_pdf", project="pdf_extractor",
                details={"task_id": task_name, "total": len(figures)},
                ip_address=get_ip(), success=True,
            )
            logger.info(f"任務完成：{task_name}，提取 {len(figures)} 張")

            return jsonify({
                "task_id":         task_name,
                "original_name":   file.filename,
                "total_extracted": len(figures),
                "figures": [
                    {
                        "figure_id": f["figure_id"],
                        "page":      f["page"],
                        "filename":  f["filename"],
                        "distance":  f["distance"],
                    }
                    for f in figures
                ],
            })

        except Exception as e:
            db.finish_task(task_name, total_extracted=0, error_message=str(e))
            db.create_log(
                action="upload_pdf", project="pdf_extractor",
                details={"task_id": task_name, "error": str(e)},
                ip_address=get_ip(), success=False,
            )
            logger.error(f"處理 PDF 失敗: {e}", exc_info=True)
            return api_error(f"PDF 處理失敗：{str(e)}", 500)


@app.route("/api/image/<int:figure_id>", methods=["GET"])
def get_image(figure_id):
    """依圖片 DB id 取得圖片（從 DB 讀取二進位）"""
    with DBHandler() as db:
        result = db.get_figure_image(figure_id)
    if not result:
        return api_error("找不到圖片", 404)
    image_bytes, mime = result
    resp = send_file(io.BytesIO(image_bytes), mimetype=mime)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.route("/api/download/<path:task_id>", methods=["GET"])
def download_zip(task_id):
    """從 DB 讀取所有圖片，打包成 ZIP 回傳（純記憶體）"""
    with DBHandler() as db:
        task = db.get_task(task_id)
        if not task:
            return api_error("找不到任務", 404)
        figures = db.get_figures_by_task(task_id)

    if not figures:
        return api_error("此任務沒有圖片", 404)

    zip_buffer = io.BytesIO()
    with DBHandler() as db:
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for fig in figures:
                result = db.get_figure_image(fig["id"])
                if result:
                    image_bytes, _ = result
                    zf.writestr(fig["filename"], image_bytes)

    zip_buffer.seek(0)
    safe_task = safe_name(task_id)
    return send_file(
        zip_buffer,
        mimetype="application/zip",
        as_attachment=True,
        download_name=f"{safe_task}_figures.zip",
    )


@app.route("/api/tasks", methods=["GET"])
def list_tasks():
    """列出任務，支援 ?campus= &status= &search= &limit= &offset= 篩選"""
    campus = request.args.get("campus")
    status = request.args.get("status")
    search = request.args.get("search", "").strip() or None
    try:
        limit  = min(int(request.args.get("limit",  50)), 200)
        offset = max(int(request.args.get("offset",  0)),   0)
    except ValueError:
        limit, offset = 50, 0

    with DBHandler() as db:
        tasks = db.get_all_tasks(campus=campus, status=status, search=search, limit=limit, offset=offset)
        total = db.count_tasks(campus=campus, status=status, search=search)

    if tasks is None:
        return api_error("查詢失敗", 500)

    for t in tasks:
        t["count"]  = t.get("total_extracted", 0)
        t["images"] = [f["filename"] for f in (t.get("figures") or [])]

    return jsonify({
        "tasks":  tasks,
        "total":  total,
        "limit":  limit,
        "offset": offset,
    })


@app.route("/api/tasks/<path:task_id>", methods=["GET"])
def get_task(task_id):
    """取得單一任務詳情（含圖片 metadata，不含二進位）"""
    with DBHandler() as db:
        task = db.get_task(task_id)
        if not task:
            return api_error("找不到任務", 404)
        task["figures"] = db.get_figures_by_task(task_id) or []
    return jsonify(task)


@app.route("/api/tasks/<path:task_id>", methods=["DELETE"])
def delete_task(task_id):
    """刪除任務（CASCADE 自動刪除所有圖片）"""
    with DBHandler() as db:
        if not db.delete_task(task_id):
            return api_error("找不到任務或刪除失敗", 404)
        db.create_log(
            action="delete_task", project="pdf_extractor",
            details={"task_id": task_id},
            ip_address=get_ip(),
        )
    return jsonify({"message": f"任務 {task_id} 已刪除"})


@app.route("/api/figures/<int:figure_id>", methods=["DELETE"])
def delete_figure(figure_id):
    """刪除單張圖片"""
    with DBHandler() as db:
        if not db.delete_figure(figure_id):
            return api_error("找不到圖片或刪除失敗", 404)
    return jsonify({"message": f"圖片 {figure_id} 已刪除"})


@app.route("/api/stats", methods=["GET"])
def stats():
    """Dashboard 統計數據"""
    with DBHandler() as db:
        data = db.get_stats()
    if data is None:
        return api_error("查詢失敗", 500)
    return jsonify(data)


@app.route("/api/user-logs", methods=["GET"])
def list_user_logs():
    """
    查詢 user_logs，只回傳：
    - action_time
    - input_details
    - output_details

    支援：
    ?project=healthhub
    ?search=xxx
    ?limit=50
    ?offset=0
    """
    project = request.args.get("project", "").strip() or None
    search = request.args.get("search", "").strip() or None

    try:
        limit = min(int(request.args.get("limit", 50)), 200)
        offset = max(int(request.args.get("offset", 0)), 0)
    except ValueError:
        limit, offset = 50, 0

    try:
        with DBHandler() as db:
            logs = db.get_user_logs(
                project=project,
                search=search,
                limit=limit,
                offset=offset,
            )
            total = db.count_user_logs(
                project=project,
                search=search,
            )

        return jsonify({
            "logs": logs,
            "total": total,
            "limit": limit,
            "offset": offset,
            "project": project,
        })
    except Exception as e:
        logger.error(f"讀取 user_logs 失敗: {e}", exc_info=True)
        return api_error(f"讀取 user_logs 失敗：{str(e)}", 500)

@app.route("/api/user-log-projects", methods=["GET"])
def list_user_log_projects():
    try:
        with DBHandler() as db:
            projects = db.get_distinct_projects()

        return jsonify({
            "projects": projects
        })
    except Exception as e:
        logger.error(f"讀取 user_logs project 清單失敗: {e}", exc_info=True)
        return api_error(f"讀取 project 清單失敗：{str(e)}", 500)

# ─────────────────────────────────────────────
# 全域錯誤處理
# ─────────────────────────────────────────────
@app.errorhandler(404)
def not_found(e):
    return api_error("路由不存在", 404)

@app.errorhandler(500)
def server_error(e):
    return api_error("伺服器內部錯誤", 500)

@app.errorhandler(413)
def too_large(e):
    return api_error("檔案過大", 413)


if __name__ == "__main__":
    debug = os.getenv("DEBUG", "0").strip() == "1"
    app.run(debug=debug, port=80, host="0.0.0.0")
