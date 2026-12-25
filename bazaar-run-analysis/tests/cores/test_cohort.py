from datetime import date, datetime
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/cores"))
import cohort


class CohortTest(unittest.TestCase):
    def test_companion_only_cutoff_and_confirmed_coreless(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "history.db"
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE runs(id,realRunId,hero,startedUtc,endedUtc,outcome,victories,day)")
            db.execute("CREATE TABLE events(id,seq,runId,type,timestampUtc,payloadJson)")
            start = "2026-11-07T15:00:00Z"
            for rid, end in (("a", "2026-11-07T15:59:59Z"), ("b", "2026-11-07T16:00:00Z"),
                             ("c", "2026-11-07T15:59:58Z")):
                db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?)",
                           (rid, "real-" + rid, "Dooley", start, end, "Win", 10, 10))
            alternative = {"TemplateId": "other", "InstanceId": "option2", "Kind": "EncounterStep"}
            menu = {"Context": "LevelUpState", "Options": [{"TemplateId": cohort.INIT_ID, "InstanceId": "option1"}, alternative]}
            for i, (kind, data) in enumerate([("OptionsPresented", menu), ("Selected", alternative)]):
                event = dict(data, Board={"level": 3}, Day=2, TimestampUtc=start)
                db.execute("INSERT INTO events VALUES (?,?,?,?,?,?)", (i, i, "a", kind, start, json.dumps(event)))
            db.commit()
            db.close()
            legacy = root / "empty-legacy"
            sqlite3.connect(legacy).close()
            with patch.object(cohort, "load_catalog", return_value={}):
                sample = cohort.collect(date(2026, 11, 7), root / "absent-bpp", path, legacy)
                cross_midnight = cohort.collect(date(2026, 11, 8), root / "absent-bpp", path, root / "absent-legacy",
                                                start=date(2026, 11, 8), as_of=datetime.fromisoformat("2026-11-08T00:00:01+08:00"))
            self.assertEqual(set(sample["runs"]), {"real-a", "real-c"})
            self.assertEqual(sample["runs"]["real-a"]["core_kind"], "coreless")
            self.assertEqual(sample["runs"]["real-c"]["core_kind"], "unknown")
            self.assertEqual(sample["sources"][-1]["wins"], 2)
            self.assertEqual(list(cross_midnight["runs"]), ["real-b"])
            self.assertLess(cross_midnight["runs"]["real-b"]["started_at_ms"], cross_midnight["start_ms"])
            self.assertEqual(cross_midnight["sources"][-1]["wins"], 1)

    def test_conflicting_direct_choices(self):
        run = {"core_kind": "unknown", "ended_at_ms": 100}
        picks = [{"template_id": t, "ts_ms": 90} for t in ("a", "b")]
        cohort._classify(run, picks, [], None)
        self.assertEqual(run["core_kind"], "unknown")
        self.assertIn("冲突", run["core_evidence"])

    def test_end_of_run_screenshot_survives_purged_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "bazaarplusplus.db"
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE runs(run_id,hero,started_at_ms,ended_at_ms,status,victories,final_day)")
            db.execute("""CREATE TABLE run_screenshots(run_id,hero_name,day,victories_at_capture,
                       captured_at_ms,image_relative_path,capture_source,is_primary)""")
            db.execute("CREATE TABLE bundle_outbox(run_id,sealed_at_ms)")
            stamp = cohort.millis("2026-11-07T12:00:00+08:00")
            for rid, hero, wins, kind in [("win", "Dooley", 10, "end_of_run_auto"),
                                          ("loss", "Dooley", 8, "end_of_run_auto"),
                                          ("manual", "Dooley", 10, "manual"),
                                          ("other", "Vanessa", 10, "end_of_run_auto")]:
                db.execute("INSERT INTO run_screenshots VALUES(?,?,?,?,?,?,?,1)",
                           (rid, hero, 12, wins, stamp, rid + ".png", kind))
            db.executemany("INSERT INTO bundle_outbox VALUES (?,?)", [("before", stamp), ("inside", stamp + 86400000)])
            db.commit()
            db.close()
            with patch.object(cohort, "load_catalog", return_value={}):
                sample = cohort.collect(date(2026, 11, 7), path, root / "absent-comp", root / "absent-legacy")
                later = cohort.collect(date(2026, 11, 8), path, root / "absent-comp", root / "absent-legacy",
                                       start=date(2026, 11, 8))
            self.assertEqual(list(sample["runs"]), ["win"])
            self.assertTrue(sample["runs"]["win"]["screenshot_only"])
            self.assertIsNone(sample["runs"]["win"]["started_at_ms"])
            self.assertEqual(sample["runs"]["win"]["core_kind"], "unknown")
            self.assertEqual(later["runs"], {})
            self.assertEqual(later["sources"][1]["wins"], 0)
            self.assertEqual([x["run_id"] for x in later["upload_index_only"]], ["inside"])

    def test_steam_manual_win_requires_reviewed_bytes_and_preserves_unknown_day(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "userdata/user/760/remote/1617400/screenshots"
            folder.mkdir(parents=True)
            image = folder / "20261006234927_1.jpg"
            image.write_bytes(b"reviewed")
            manifest = root / "steam-boards.json"
            manifest.write_text(json.dumps({image.name: {"sha256": hashlib.sha256(b"reviewed").hexdigest(),
                                "core_template_id": None, "items": [], "complete": True}}))
            bpp = root / "steamapps/common/game/bpp/bazaarplusplus.db"
            z = cohort.millis("2026-11-08T00:00:00+08:00")
            with patch.object(cohort, "STEAM_BOARDS", manifest):
                runs = {}
                cohort._steam_finals(bpp, z, runs, [], {})
                run, = runs.values()
                self.assertEqual(run["core_kind"], "final_coreless")
                self.assertIsNone(run["final_day"])
                self.assertIsNone(run["core_pick_ms"])
                image.write_bytes(b"another image")
                runs = {}
                cohort._steam_finals(bpp, z, runs, [], {})
                self.assertEqual(runs, {})


if __name__ == "__main__":
    unittest.main()
