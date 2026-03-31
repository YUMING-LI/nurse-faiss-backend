# -*- coding: utf-8 -*-
import sys
import os
import types
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 設定測試環境變數
os.environ.setdefault("DB_NAME", "test_db")
os.environ.setdefault("DB_USER", "postgres")
os.environ.setdefault("DB_PASSWORD", "test")
os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("DB_PORT", "5432")
os.environ.setdefault("ALLOWED_ORIGINS", "http://localhost")


def _stub_module(name, attrs=None):
    """建立空的 stub module"""
    mod = types.ModuleType(name)
    if attrs:
        for k, v in attrs.items():
            setattr(mod, k, v)
    sys.modules[name] = mod
    return mod


# ── 在 import app 前 stub 掉重度依賴 ──────────────────────────────────────
if "fitz" not in sys.modules:
    fitz_mod = _stub_module("fitz")
    fitz_mod.open = lambda **kw: None
    fitz_mod.Pixmap = type("Pixmap", (), {"n": 3, "tobytes": lambda s, f: b"", "__init__": lambda s, *a: None})
    fitz_mod.csRGB = "csRGB"

if "psycopg2" not in sys.modules:
    pg_mod = _stub_module("psycopg2")
    pg_mod.connect = lambda **kw: None
    pg_mod.OperationalError = Exception
    pg_mod.Error = Exception
    pg_mod.Binary = lambda x: x
    extras_mod = _stub_module("psycopg2.extras")
    extras_mod.RealDictCursor = None
    extras_mod.execute_values = lambda *a, **kw: None
    pg_mod.extras = extras_mod

if "pdfplumber" not in sys.modules:
    _stub_module("pdfplumber")

if "python_dotenv" not in sys.modules:
    try:
        import dotenv  # noqa
    except ImportError:
        _stub_module("dotenv")


@pytest.fixture
def app(mocker):
    """建立 Flask 測試應用（mock DB 初始化）"""
    mocker.patch("app.auto_setup")

    # 清除 app 快取以重新 import
    if "app" in sys.modules:
        del sys.modules["app"]
    if "db" in sys.modules:
        del sys.modules["db"]

    import app as flask_app_module
    flask_app_module.app.config["TESTING"] = True
    return flask_app_module.app


@pytest.fixture
def client(app):
    return app.test_client()
