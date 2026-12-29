import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import picks_recent_results as recent


def test_local_default_reads_the_project_cache_not_a_missing_production_disk():
    source = Path(recent.__file__)
    node = next(node for node in ast.parse(source.read_text()).body
                if isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id == "_DISK_DIR" for target in node.targets))
    class LocalPath(type(Path())):
        def is_dir(self):
            return False if str(self) == "/data" else super().is_dir()
    env = {"Path": LocalPath, "os": SimpleNamespace(environ={}), "__file__": str(source)}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), env)
    assert env["_DISK_DIR"] == source.resolve().parent / ".cache/picks_recent"


def test_saved_current_board_does_not_rebuild_on_worker_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(recent, "_DISK_DIR", tmp_path)
    monkeypatch.setattr(recent, "_CACHE", {})
    from sports.NCAAW import EFFICIENCY_RESULTS_MARKER
    html = "<section>Saved current results</section>" + EFFICIENCY_RESULTS_MARKER
    recent._save_disk("NCAAW", html, "")
    with patch.object(recent, "_build_block", side_effect=AssertionError("Cold rebuild must not run")):
        assert recent._cached_recent("NCAAW") == (html, "")
