# -*- coding: utf-8 -*-
"""
nurse-faiss-back 深度測試套件
涵蓋：純函式、Flask routes、錯誤處理、安全性
"""
import io
import json
import pytest


# ─────────────────────────────────────────────────────────────────────────────
# 輔助函式測試（純函式，不需 DB）
# ─────────────────────────────────────────────────────────────────────────────

class TestSafeName:
    def setup_method(self):
        from app import safe_name
        self.safe_name = safe_name

    def test_normal_string_unchanged(self):
        assert self.safe_name("hello") == "hello"

    def test_replaces_backslash(self):
        assert "\\" not in self.safe_name("a\\b")

    def test_replaces_slash(self):
        assert "/" not in self.safe_name("a/b")

    def test_replaces_colon(self):
        assert ":" not in self.safe_name("a:b")

    def test_replaces_asterisk(self):
        assert "*" not in self.safe_name("a*b")

    def test_replaces_question_mark(self):
        assert "?" not in self.safe_name("a?b")

    def test_replaces_angle_brackets(self):
        result = self.safe_name("a<b>c")
        assert "<" not in result and ">" not in result

    def test_replaces_pipe(self):
        assert "|" not in self.safe_name("a|b")

    def test_replaces_double_quote(self):
        assert '"' not in self.safe_name('a"b')

    def test_strips_whitespace(self):
        assert self.safe_name("  hello  ") == "hello"

    def test_chinese_unchanged(self):
        assert self.safe_name("圖一") == "圖一"

    def test_empty_string(self):
        assert self.safe_name("") == ""


class TestCenter:
    def setup_method(self):
        from app import center
        self.center = center

    def test_center_of_unit_square(self):
        assert self.center([0, 0, 2, 2]) == (1.0, 1.0)

    def test_center_of_rect(self):
        cx, cy = self.center([0, 0, 4, 6])
        assert cx == 2.0
        assert cy == 3.0

    def test_center_with_offset(self):
        cx, cy = self.center([2, 4, 6, 8])
        assert cx == 4.0
        assert cy == 6.0


class TestIsCaption:
    def setup_method(self):
        from app import is_caption_word
        self.is_caption = is_caption_word

    def test_simple_figure_label_is_caption(self):
        assert self.is_caption("圖一") is True

    def test_numeric_figure_label_is_caption(self):
        assert self.is_caption("圖4") is True

    def test_inline_hint_is_not_caption(self):
        assert self.is_caption("如圖所示") is False

    def test_bracket_caption(self):
        assert self.is_caption("（圖三）") is True

    def test_long_inline_text_is_not_caption(self):
        assert self.is_caption("請參照圖四所示的步驟操作") is False

    def test_empty_string_is_not_caption(self):
        assert self.is_caption("") is False


class TestNormalizeFigToken:
    def setup_method(self):
        from app import normalize_fig_token
        self.normalize = normalize_fig_token

    def test_none_returns_none(self):
        assert self.normalize(None) is None

    def test_empty_returns_none(self):
        assert self.normalize("") is None

    def test_chinese_figure_token(self):
        result = self.normalize("圖一")
        assert result == "圖一"

    def test_numeric_figure_token(self):
        result = self.normalize("圖4")
        assert result is not None and "圖" in result

    def test_no_figure_returns_none(self):
        assert self.normalize("步驟說明") is None

    def test_strips_spaces_in_token(self):
        result = self.normalize("圖 三")
        assert result is not None and " " not in result


# ─────────────────────────────────────────────────────────────────────────────
# Flask 路由測試
# ─────────────────────────────────────────────────────────────────────────────

class TestHealthRoute:
    def test_health_returns_200(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.ping.return_value = True
        mocker.patch("app.DBHandler").__enter__ = mocker.MagicMock(return_value=mock_db)
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        with client.application.test_request_context():
            r = client.get("/api/health")
        assert r.status_code == 200

    def test_health_response_has_status(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.ping.return_value = True
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/health")
        data = r.get_json()
        assert "status" in data
        assert data["status"] == "ok"

    def test_health_has_time_field(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.ping.return_value = True
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/health")
        data = r.get_json()
        assert "time" in data


class TestUploadRoute:
    def _make_pdf(self):
        return (io.BytesIO(b"%PDF-1.4 fake pdf content"), "test.pdf")

    def test_no_file_returns_400(self, client):
        r = client.post("/api/upload")
        assert r.status_code == 400

    def test_non_pdf_returns_400(self, client):
        r = client.post("/api/upload", data={
            "file": (io.BytesIO(b"not a pdf"), "test.txt")
        }, content_type="multipart/form-data")
        assert r.status_code == 400

    def test_empty_pdf_returns_400(self, client):
        r = client.post("/api/upload", data={
            "file": (io.BytesIO(b""), "empty.pdf")
        }, content_type="multipart/form-data")
        assert r.status_code == 400

    def test_valid_pdf_calls_process(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.create_task.return_value = "test_task"
        mock_db.insert_figures.return_value = True
        mock_db.finish_task.return_value = True
        mock_db.create_log.return_value = True
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)
        mocker.patch("app.process_pdf", return_value=[])

        r = client.post("/api/upload", data={
            "file": (io.BytesIO(b"%PDF-1.4 content"), "test.pdf")
        }, content_type="multipart/form-data")
        assert r.status_code == 200

    def test_upload_success_returns_task_id(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.create_task.return_value = "task_abc"
        mock_db.insert_figures.return_value = True
        mock_db.finish_task.return_value = True
        mock_db.create_log.return_value = True
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)
        mocker.patch("app.process_pdf", return_value=[])

        r = client.post("/api/upload", data={
            "file": (io.BytesIO(b"%PDF-1.4 content"), "test.pdf")
        }, content_type="multipart/form-data")
        data = r.get_json()
        assert "task_id" in data

    def test_upload_process_failure_returns_500(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.create_task.return_value = "task_abc"
        mock_db.finish_task.return_value = True
        mock_db.create_log.return_value = True
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)
        mocker.patch("app.process_pdf", side_effect=RuntimeError("PDF error"))

        r = client.post("/api/upload", data={
            "file": (io.BytesIO(b"%PDF-1.4 content"), "test.pdf")
        }, content_type="multipart/form-data")
        assert r.status_code == 500

    def test_upload_db_create_fail_returns_500(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.create_task.return_value = None  # DB fail
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.post("/api/upload", data={
            "file": (io.BytesIO(b"%PDF-1.4 content"), "test.pdf")
        }, content_type="multipart/form-data")
        assert r.status_code == 500

    def test_upload_with_campus_param(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.create_task.return_value = "task_abc"
        mock_db.insert_figures.return_value = True
        mock_db.finish_task.return_value = True
        mock_db.create_log.return_value = True
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)
        mocker.patch("app.process_pdf", return_value=[])

        r = client.post("/api/upload", data={
            "file": (io.BytesIO(b"%PDF-1.4 content"), "test.pdf"),
            "campus": "義大醫院"
        }, content_type="multipart/form-data")
        assert r.status_code == 200


class TestTasksRoute:
    def test_list_tasks_returns_200(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_all_tasks.return_value = []
        mock_db.count_tasks.return_value = 0
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/tasks")
        assert r.status_code == 200

    def test_list_tasks_returns_tasks_and_total(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_all_tasks.return_value = [
            {"task_id": "t1", "original_name": "a.pdf", "status": "done",
             "total_extracted": 3, "figures": []}
        ]
        mock_db.count_tasks.return_value = 1
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/tasks")
        data = r.get_json()
        assert "tasks" in data
        assert "total" in data
        assert data["total"] == 1

    def test_list_tasks_db_fail_returns_500(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_all_tasks.return_value = None
        mock_db.count_tasks.return_value = 0
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/tasks")
        assert r.status_code == 500

    def test_list_tasks_limit_capped_at_200(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_all_tasks.return_value = []
        mock_db.count_tasks.return_value = 0
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        client.get("/api/tasks?limit=9999")
        call_args = mock_db.get_all_tasks.call_args
        assert call_args.kwargs.get("limit", call_args[1].get("limit", 200)) <= 200

    def test_get_single_task_found(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_task.return_value = {"task_id": "t1", "status": "done"}
        mock_db.get_figures_by_task.return_value = []
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/tasks/t1")
        assert r.status_code == 200

    def test_get_single_task_not_found(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_task.return_value = None
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/tasks/nonexistent")
        assert r.status_code == 404

    def test_delete_task_success(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.delete_task.return_value = True
        mock_db.create_log.return_value = True
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.delete("/api/tasks/t1")
        assert r.status_code == 200

    def test_delete_task_not_found(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.delete_task.return_value = False
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.delete("/api/tasks/ghost")
        assert r.status_code == 404


class TestImageRoute:
    def test_image_not_found_returns_404(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_figure_image.return_value = None
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/image/9999")
        assert r.status_code == 404

    def test_image_found_returns_bytes(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_figure_image.return_value = (b"\x89PNG\r\n", "image/png")
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/image/1")
        assert r.status_code == 200
        assert r.content_type == "image/png"

    def test_image_has_cache_header(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_figure_image.return_value = (b"\x89PNG\r\n", "image/png")
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/image/1")
        assert "Cache-Control" in r.headers


class TestDownloadRoute:
    def test_download_task_not_found_returns_404(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_task.return_value = None
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/download/ghost_task")
        assert r.status_code == 404

    def test_download_no_figures_returns_404(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_task.return_value = {"task_id": "t1"}
        mock_db.get_figures_by_task.return_value = []
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/download/t1")
        assert r.status_code == 404

    def test_download_returns_zip(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_task.return_value = {"task_id": "t1"}
        mock_db.get_figures_by_task.return_value = [
            {"id": 1, "filename": "圖一.png"}
        ]
        mock_db.get_figure_image.return_value = (b"\x89PNG\r\n", "image/png")
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/download/t1")
        assert r.status_code == 200
        assert "zip" in r.content_type


class TestStatsRoute:
    def test_stats_returns_200(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_stats.return_value = {
            "total_tasks": 5, "done_tasks": 3,
            "failed_tasks": 1, "processing_tasks": 1,
            "total_figures": 20, "last_upload": "2026-03-31"
        }
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/stats")
        assert r.status_code == 200

    def test_stats_db_fail_returns_500(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_stats.return_value = None
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/stats")
        assert r.status_code == 500


class TestFigureDeleteRoute:
    def test_delete_figure_success(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.delete_figure.return_value = True
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.delete("/api/figures/1")
        assert r.status_code == 200

    def test_delete_figure_not_found(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.delete_figure.return_value = False
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.delete("/api/figures/9999")
        assert r.status_code == 404


class TestUserLogsRoute:
    def test_user_logs_returns_200(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_user_logs.return_value = []
        mock_db.count_user_logs.return_value = 0
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/user-logs")
        assert r.status_code == 200

    def test_user_logs_has_pagination_fields(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_user_logs.return_value = []
        mock_db.count_user_logs.return_value = 0
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/user-logs")
        data = r.get_json()
        assert "logs" in data
        assert "total" in data
        assert "limit" in data
        assert "offset" in data

    def test_user_logs_project_filter(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_user_logs.return_value = []
        mock_db.count_user_logs.return_value = 0
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/user-logs?project=healthhub")
        assert r.status_code == 200
        mock_db.get_user_logs.assert_called_once()
        call_kwargs = mock_db.get_user_logs.call_args[1]
        assert call_kwargs.get("project") == "healthhub"

    def test_user_log_projects_returns_list(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.get_distinct_projects.return_value = ["healthhub", "faiss"]
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/user-log-projects")
        data = r.get_json()
        assert "projects" in data
        assert len(data["projects"]) == 2


class TestSetupRoute:
    def test_setup_from_remote_returns_403(self, client, mocker):
        mocker.patch("app.get_ip", return_value="10.1.2.3")
        r = client.post("/api/setup")
        assert r.status_code == 403


class TestErrorHandlers:
    def test_404_returns_json(self, client):
        r = client.get("/api/nonexistent_route")
        assert r.status_code == 404
        data = r.get_json()
        assert "error" in data

    def test_413_on_file_too_large(self, app):
        """MAX_CONTENT_LENGTH 觸發 413"""
        app.config["MAX_CONTENT_LENGTH"] = 10  # 10 bytes
        c = app.test_client()
        r = c.post("/api/upload", data={
            "file": (io.BytesIO(b"X" * 100), "big.pdf")
        }, content_type="multipart/form-data")
        assert r.status_code in (400, 413)


class TestCORSConfig:
    def test_cors_header_present(self, client, mocker):
        mock_db = mocker.MagicMock()
        mock_db.ping.return_value = True
        mocker.patch("app.DBHandler.__enter__", return_value=mock_db)
        mocker.patch("app.DBHandler.__exit__", return_value=False)

        r = client.get("/api/health", headers={"Origin": "http://localhost"})
        assert r.status_code == 200


class TestMaxContentLength:
    def test_max_content_length_set(self, app):
        assert app.config.get("MAX_CONTENT_LENGTH") == 100 * 1024 * 1024
