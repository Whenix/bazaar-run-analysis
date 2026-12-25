from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from sync_history import publish
import sync_history as publisher


class LatestReport(unittest.TestCase):
    def test_publisher_follows_completed_runs_and_catches_up_after_offline_play(self):
        end_times = {"first": None}
        renders = []

        def sync():
            completed = sorted((end, rid) for rid, end in end_times.items() if end is not None)
            return {"latest_id": completed[-1][1] if completed else None, "revision": len(completed)}

        def build(rid):
            renders.append(rid)
            return f"<html>{rid}</html>"

        modules = {
            "history": SimpleNamespace(sync_history=sync),
            "dashboard": SimpleNamespace(render=lambda rid, path: path.write_text(build(rid), encoding="utf-8")),
        }
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "assets").mkdir()
            (root / "assets" / "report.html").write_text("template", encoding="utf-8")
            latest = root / "latest.html"
            database = root / "shared" / "history.sqlite3"
            modules["history"].DATABASE = database
            error_log = database.parent / "latest-error.txt"
            with patch.dict(sys.modules, modules), patch.multiple(publisher, ROOT=root, LATEST=latest), \
                    patch.object(publisher, "sync_archive"):
                publisher.main()
                self.assertTrue((database.parent / "latest.lock").exists())
                self.assertFalse(latest.exists())
                self.assertEqual(renders, [])

                end_times["first"] = 100
                publisher.main()
                first = latest.read_bytes()
                stamp = latest.stat().st_mtime_ns
                self.assertIn(b"<html>first</html>", first)
                with patch.object(modules["history"], "sync_history", side_effect=OSError("temporary source error")):
                    with self.assertRaises(OSError):
                        publisher.main()
                self.assertIn("temporary source error", error_log.read_text(encoding="utf-8"))

                end_times["second"] = None
                publisher.main()
                self.assertFalse(error_log.exists())
                self.assertEqual(latest.read_bytes(), first)
                self.assertEqual(latest.stat().st_mtime_ns, stamp)
                self.assertEqual(renders, ["first"])

                end_times["second"] = 200
                publisher.main()
                self.assertIn(b"<html>second</html>", latest.read_bytes())
                self.assertEqual(renders, ["first", "second"])

                # Two more runs settled while the publisher was offline; the
                # insertion order intentionally differs from settlement order.
                end_times.update({"fourth": 400, "third": 300, "still playing": None})
                publisher.main()
                publisher.main()
                self.assertIn(b"<html>fourth</html>", latest.read_bytes())
                self.assertEqual(renders, ["first", "second", "fourth"])

    def test_retry_keeps_previous_report_and_skips_unchanged_revision(self):
        def render(run_id, path):
            path.write_text(f"<html>{run_id}</html>", encoding="utf-8")

        def interrupted(run_id, path):
            path.write_text("incomplete", encoding="utf-8")
            raise RuntimeError("interrupted")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "latest.html"
            self.assertTrue(publish(path, "first", 1, 0, render))
            previous = path.read_bytes()
            self.assertFalse(publish(path, "first", 1, 0, interrupted))
            with self.assertRaises(RuntimeError):
                publish(path, "second", 2, 0, interrupted)
            self.assertEqual(path.read_bytes(), previous)
            self.assertEqual(list(path.parent.iterdir()), [path])
            self.assertTrue(publish(path, "second", 2, 0, render))
            self.assertIn(b"second", path.read_bytes())
            self.assertTrue(publish(path, "second", 3, 0, render))
