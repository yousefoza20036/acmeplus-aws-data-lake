"""v1.3.2: every file uses the lib API that really exists.

v1.3.1 changed lib/targets.py (evaluate_all, unit helpers). A caller that uses a removed function, or calls one with
the wrong arguments, only fails when that page is opened. This test reads every view, lib module, app.py and test
(without running them) and checks, for each `from lib import x` / `from lib import x as y` / `from lib.x import y`:
  - every `x.name` it uses exists in lib/x.py
  - every call `x.func(...)` fits the function's signature (number of positional arguments, keyword names)
"""
import ast
import importlib
import inspect
from pathlib import Path

import pytest

DASH = Path(__file__).resolve().parent.parent
FILES = sorted([DASH / "app.py", *(DASH / "views").glob("*.py"), *(DASH / "lib").glob("*.py"),
                *(DASH / "tests").glob("*.py")])


def _aliases(tree: ast.AST) -> tuple[dict, list]:
    """{local name: lib module} and [(module, imported name, line)] for `from lib.x import name`."""
    mods, names = {}, []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "lib":
            for a in node.names:
                mods[a.asname or a.name] = importlib.import_module(f"lib.{a.name}")
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("lib."):
            m = importlib.import_module(node.module)
            names += [(m, a.name, node.lineno) for a in node.names]
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.startswith("lib.") and a.asname:
                    mods[a.asname] = importlib.import_module(a.name)
    return mods, names


def _problems(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    mods, names = _aliases(tree)
    out = [f"line {line}: {m.__name__} has no {n!r}" for m, n, line in names if not hasattr(m, n)]
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in mods \
                and isinstance(node.ctx, ast.Load):
            mod = mods[node.value.id]
            if not hasattr(mod, node.attr):
                out.append(f"line {node.lineno}: {mod.__name__} has no {node.attr!r}")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and isinstance(node.func.value, ast.Name) and node.func.value.id in mods:
            fn = getattr(mods[node.func.value.id], node.func.attr, None)
            if not callable(fn) or any(isinstance(a, ast.Starred) for a in node.args) \
                    or any(k.arg is None for k in node.keywords):
                continue
            try:
                sig = inspect.signature(fn)
            except (TypeError, ValueError):
                continue
            try:
                sig.bind(*[None] * len(node.args), **{k.arg: None for k in node.keywords})
            except TypeError as e:
                out.append(f"line {node.lineno}: {mods[node.func.value.id].__name__}.{node.func.attr}(): {e}")
    return out


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.relative_to(DASH).as_posix())
def test_every_lib_name_and_call_exists(path):
    assert _problems(path) == []


def test_the_v131_crashes_would_be_caught(tmp_path):
    """The two calls that crashed on a dashboard still running the v1.3 lib code are reported by this check."""
    bad = tmp_path / "bad_view.py"
    bad.write_text("from lib import targets\n"
                   "targets.evaluate_all(ctx, summary, series, items, 'extra')\n"
                   "targets.no_such_helper('mrr')\n", encoding="utf-8")
    found = _problems(bad)
    assert any("evaluate_all()" in p and "too many positional" in p for p in found)
    assert any("no 'no_such_helper'" in p for p in found)


def test_scan_covers_every_view_and_tool_module():
    rel = {p.relative_to(DASH).as_posix() for p in FILES}
    for f in ("views/01_overview.py", "views/12_my_board.py", "views/14_targets.py", "views/15_watch_rules.py",
              "lib/targets.py", "lib/watch.py", "lib/board.py", "lib/state_store.py", "lib/kpi_units.py"):
        assert f in rel
