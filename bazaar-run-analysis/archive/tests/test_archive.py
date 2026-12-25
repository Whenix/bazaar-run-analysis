"""Check the offline bundle, incremental updates and recorder retention."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import archive
from history import SCHEMA, SINCE_MS


class Collection(unittest.TestCase):
    def test_resume_switch_update_and_repair(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            database = root / "history.db"
            directory = root / archive.FOLDER
            photo = root / "before.png"
            photo.write_bytes(b"recorded screenshot")
            with closing(sqlite3.connect(database)) as db:
                db.executescript(SCHEMA)

                def add(rid, start, n, wins):
                    signature = json.dumps([3, {"comp": [rid, "Dooley", start, start + 10, wins, 1, [n, None]]}])
                    db.execute("INSERT OR REPLACE INTO runs VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                               (rid, "Dooley", "core", "测试核心", "直接点选", wins, 1, start + 10, 1, signature, start))
                    db.commit()

                add("older:source", SINCE_MS - 1, 1, 7)
                add("latest", SINCE_MS + 5, 12, 10)
                builds = []

                def build(rid, row):
                    builds.append(rid)
                    data = dict(id=rid, title="杜利的对局路线", days=[], origins={}, income={"complete": False})
                    if rid == "older:source":
                        data["settlement_image"] = photo.as_uri()
                    else:
                        data["days"] = [dict(day=1, hours=[dict(hour=1, choices=[{"tid": "e", "selected": True}])],
                                             fights=[], sales=[dict(id="sold", hour=5, gold=7)],
                                             credits=[dict(hour=5, kind="sale", source="卖出", amount=7)])]
                    return data

                def images(events, items, boards):
                    return dict.fromkeys(events | items | boards, "data:image/webp;base64,d2VicA==")

                def sync(revision):
                    return archive.sync_archive(root, database, dict(revision=revision, latest_id="latest"), workers=1)

                with patch("report.build_archive_run", side_effect=build), patch("artwork.illustrations", side_effect=images):
                    with patch.object(archive, "_export_art", side_effect=OSError("interrupted")):
                        with self.assertRaises(OSError):
                            sync(1)
                    self.assertFalse((directory / "index.js").exists())
                    self.assertEqual(builds, ["latest", "older:source"])
                    builds.clear()
                    self.assertTrue(sync(1))
                    self.assertFalse(sync(1))
                    self.assertEqual(builds, [])
                    index = archive._read(directory / "index.js", archive.INDEX)
                    newest, old = index["runs"]
                    self.assertEqual([(r["current_version"], r["coverage"]) for r in (newest, old)],
                                     [(True, "route"), (False, "settlement")])
                    self.assertNotIn(":", Path(old["route"]).name)
                    self.assertEqual((root / old["settlement_image"]).read_bytes(), photo.read_bytes())
                    latest_path = root / newest["route"]
                    first_stamp = latest_path.stat().st_mtime_ns

                    add("third", SINCE_MS + 2, 3, 3)
                    self.assertTrue(sync(2))
                    self.assertEqual(builds, ["third"])
                    self.assertEqual(latest_path.stat().st_mtime_ns, first_stamp)
                    self.assertEqual(archive._read(root / newest["history"], archive.COMPARISON)["reference_count"], 1)

                    builds.clear()
                    (root / old["settlement_image"]).unlink()
                    (root / newest["history"]).unlink()
                    art = archive._read(directory / "art.js", archive.ART)
                    (root / art["e"]).unlink()
                    self.assertTrue(sync(2))
                    self.assertEqual(builds, ["older:source"])
                    self.assertTrue(all(p.is_file() for p in (root / art["e"], root / old["settlement_image"], root / newest["history"])))

                    add("latest", SINCE_MS + 5, 2, 10)
                    with patch("report.build_archive_run", return_value=dict(id="latest", title="杜利的对局路线",
                            days=[], origins={}, income={"complete": False}, record_note="仅有结算记录。")):
                        self.assertTrue(sync(3))
                    kept = archive._read(latest_path, archive.ROUTE)
                    self.assertEqual(kept["days"][0]["sales"][0]["id"], "sold")
                    self.assertEqual(kept["days"][0]["credits"][0]["amount"], 7)
                    self.assertTrue(kept["days"][0]["hours"][0]["choices"][0]["selected"])
                    self.assertNotIn("record_note", kept)
