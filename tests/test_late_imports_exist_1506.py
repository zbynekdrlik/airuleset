"""#1506: `from cli_scratch_sweep import _session_uuid_live` stood inside a function, under an
`except Exception` that keeps everything on an error. The function was removed, the rung kept
every folder for ever and no test saw it. A name imported inside a function must exist."""
import ast
import importlib
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP = ("tests/", "scripts/", "skills/")


def missing(sources, modules):
    """`(file, line, module, name)` of each imported name its module of ours does not have."""
    out = []
    for f, text in sources.items():
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in modules:
                have = dir(importlib.import_module(node.module))
                out += [(f, node.lineno, node.module, a.name) for a in node.names
                        if a.name != "*" and a.name not in have and "%s.%s" % (node.module, a.name) not in modules]
    return out


def test_every_imported_name_of_our_modules_exists():
    files = [f for f in subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True,
                                       check=True).stdout.split() if not f.startswith(SKIP)]
    modules = {f[:-3].replace("/", ".").removesuffix(".__init__") for f in files}
    sources = {f: (ROOT / f).read_text(encoding="utf-8") for f in files if (ROOT / f).exists()}
    assert len(sources) > 100
    assert missing(sources, modules) == []


def test_the_check_sees_a_missing_name():
    src = {"x.py": "def f():\n    try:\n        from cli_scratch_names import gone, short_name\n    except Exception:\n        return True\n"}
    assert missing(src, {"cli_scratch_names"}) == [("x.py", 3, "cli_scratch_names", "gone")]
