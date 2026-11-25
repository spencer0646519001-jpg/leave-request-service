"""ARCH-01: domain/ 不 import adapters/、fastapi、openai、httpx、sqlite3（AST 掃描）。"""

import ast
from pathlib import Path

DOMAIN_DIR = Path(__file__).resolve().parents[2] / "app" / "domain"
FORBIDDEN_TOP_LEVEL = {"fastapi", "openai", "httpx", "sqlite3"}


def find_forbidden_imports(source: str) -> list[str]:
    violations = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            # 連同匯入的名稱一起檢查，才抓得到 `from app import adapters`
            base = "." * node.level + (node.module or "")
            sep = "." if node.module else ""
            modules = [f"{base}{sep}{alias.name}" for alias in node.names]
        else:
            continue
        for module in modules:
            parts = module.lstrip(".").split(".")
            if parts[0] in FORBIDDEN_TOP_LEVEL or "adapters" in parts:
                violations.append(module)
    return violations


def test_arch_01_domain_has_no_forbidden_imports():
    files = sorted(DOMAIN_DIR.rglob("*.py"))
    assert files, f"{DOMAIN_DIR} 沒有任何 .py 檔，掃描不能空跑"

    violations = {
        str(f.relative_to(DOMAIN_DIR)): found
        for f in files
        if (found := find_forbidden_imports(f.read_text(encoding="utf-8")))
    }

    assert violations == {}


def test_arch_01_scanner_detects_forbidden_import():
    source = "\n".join(
        [
            "import sqlite3",
            "import httpx.client",
            "from fastapi import FastAPI",
            "from openai import OpenAI",
            "from app.adapters.fakes import clock",
            "from ..adapters import llm",
            "from app import adapters",
            "from . import adapters",
            "import datetime",
            "from app.ports.clock import Clock",
        ]
    )

    assert find_forbidden_imports(source) == [
        "sqlite3",
        "httpx.client",
        "fastapi.FastAPI",
        "openai.OpenAI",
        "app.adapters.fakes.clock",
        "..adapters.llm",
        "app.adapters",
        ".adapters",
    ]
