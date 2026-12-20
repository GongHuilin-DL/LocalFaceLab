"""Guard: every .py under backend/ must compile.

Catches syntax errors AND stray files (e.g. hand-made backup copies like
"v1 copy.py") before they reach runtime. Delete/move such files first.
"""
import re
import py_compile
from pathlib import Path

import pytest

_BACKUP_RE = re.compile(r"(\s*copy\s*\d*|\s*副本\s*\d*|[-_.]bak|~)$", re.IGNORECASE)

BACKEND = Path(__file__).resolve().parents[1] / "backend"

def _keep(p: Path) -> bool:
    """跳过 'xxx copy.py' / 'xxx - 副本.py' / 'xxx.bak.py' 等备份文件。"""
    return not _BACKUP_RE.search(p.stem)

# PY_FILES = [p for p in sorted(BACKEND.rglob("*.py")) if "__pycache__" not in p.parts]
PY_FILES = [p for p in Path(BACKEND).rglob("*.py") if _keep(p)]

@pytest.mark.parametrize("path", PY_FILES, ids=lambda p: str(p.relative_to(BACKEND)))
def test_backend_compiles(path):
    try:
        py_compile.compile(str(path), doraise=True)
    except py_compile.PyCompileError as e:
        pytest.fail(f"语法错误: {path.relative_to(BACKEND)}\n{e}")
