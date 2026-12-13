"""Checks on the source code itself, to catch crashes that only happen when a page is opened."""
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
FILES = sorted([*ROOT.joinpath("mfs").rglob("*.py"), ROOT / "app.py", ROOT / "bot.py", ROOT / "alerts.py"])


def _shadowed(path: pathlib.Path) -> list[str]:
    """Names a function uses before setting them itself while a module-level name of the same name exists.

    Python then treats the name as local for the whole function, so the first use crashes with
    UnboundLocalError (this once broke the Stock deep dive page).
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    module_names = {t.id for n in tree.body if not isinstance(n, (ast.FunctionDef, ast.ClassDef))
                    for t in ast.walk(n) if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)}
    found = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        stores: dict[str, list[int]] = {}
        loads: dict[str, list[int]] = {}

        def visit(node):
            for ch in ast.iter_child_nodes(node):
                if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                    continue
                if isinstance(ch, ast.Name):
                    (stores if isinstance(ch.ctx, ast.Store) else loads).setdefault(ch.id, []).append(ch.lineno)
                visit(ch)

        visit(fn)
        declared = {n for st in ast.walk(fn) if isinstance(st, (ast.Global, ast.Nonlocal)) for n in st.names}
        params = {a.arg for a in fn.args.args + fn.args.kwonlyargs + fn.args.posonlyargs}
        for name, lines in stores.items():
            if name in declared or name in params or name not in module_names:
                continue
            if name in loads and min(loads[name]) < min(lines):
                found.append(f"{path.name}:{min(loads[name])} {fn.name}() uses '{name}' before setting it")
    return found


def test_no_function_hides_a_module_name_before_setting_it():
    problems = [p for f in FILES for p in _shadowed(f)]
    assert problems == []


def test_every_file_parses():
    for f in FILES:
        ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
