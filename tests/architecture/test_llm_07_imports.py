"""LLM-07（結構面）：LLM adapter 拿不到員工、餘額、規則、名錄，從 import 就擋住。"""

import ast
from pathlib import Path

LLM_DIR = Path(__file__).resolve().parents[2] / "app" / "adapters" / "llm"
FORBIDDEN = (
    "app.ports.repositories",
    "app.ports.directory",
    "app.ports.identity",
    "app.adapters.fakes",
    "app.adapters.sqlite",
    "app.domain.rules",
    "app.application",
)


def imported_modules(source: str) -> list[str]:
    modules = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules += [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
    return modules


def test_llm_07_llm_adapter_cannot_import_employee_data():
    files = sorted(LLM_DIR.rglob("*.py"))
    assert any(f.stat().st_size for f in files), f"{LLM_DIR} 沒有程式碼，掃描不能空跑"

    violations = {
        f.name: hits
        for f in files
        if (
            hits := [
                m
                for m in imported_modules(f.read_text(encoding="utf-8"))
                if any(m == bad or m.startswith(bad + ".") for bad in FORBIDDEN)
            ]
        )
    }

    assert violations == {}
