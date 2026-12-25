"""An imported replay remains selectable and readable without a desktop recording."""
from contextlib import closing
import gzip
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from income import load_income
from route import list_runs, load_route
from bpp_choices import msgpack


class WebArchive(unittest.TestCase):
    def test_replay_uses_website_snapshots_and_not_the_desktop_recorder(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            web, desktop = root / "web.db", root / "desktop.db"
            combat = msgpack.packb([[[[]] * 41, 1, 0, [], [], {}]], use_bin_type=True)
            bundle = [6, "mobile", None, [], [], [["b", [], [], [], [1, None, combat]]]]
            (root / "mobile.msgpack.gz").write_bytes(gzip.compress(msgpack.packb(bundle, use_bin_type=True)))
            with closing(sqlite3.connect(web)) as db, db:
                db.executescript("""
                    CREATE TABLE runs(run_id, started_at_ms, hero, victories, losses, status, game_mode,
                                      final_day, day, final_hour, hour);
                    INSERT INTO runs VALUES('mobile',1000,'Dooley',10,2,'completed','Ranked',1,1,6,6);
                    CREATE TABLE run_events(run_id,seq,kind,ts_at_ms,payload_json);
                    CREATE TABLE battles(run_id,battle_id,source,combat_kind,day,hour,recorded_at_ms);
                    INSERT INTO battles VALUES('mobile','b','LOCAL','PVPCombat',1,6,2000);
                    CREATE TABLE battle_snapshots(battle_id,player_hand_json);
                    INSERT INTO battle_snapshots VALUES('b','{"status":"CapturedEmpty","items":[]}');
                    CREATE TABLE web_records(run_id,platform,source_url,boards,income);
                """)
                card = dict(type="Item", template_id="tool", instance_id="a", size="Medium", socket="Socket_3", tier="Gold")
                snap = dict(day=1, hour=6, kind="PVP", items=None, stash=[card])
                ledger = dict(complete=True, opening_gold=15, entries=[], sale_values={}, notes={})
                db.execute("INSERT INTO web_records VALUES(?,?,?,?,?)",
                           ("mobile", "android", "https://bazaarplusplus.com/records/mobile",
                            json.dumps([snap]), json.dumps(ledger)))
            with closing(sqlite3.connect(desktop)) as db, db:
                db.executescript("""
                    CREATE TABLE runs(run_id,started_at_ms,hero,victories,status);
                    INSERT INTO runs VALUES('pc',2000,'Dooley',4,'completed');
                """)
            with (patch("paths.WEB_BPP", web), patch("route.WEB_BPP", web), patch("income.WEB_BPP", web),
                  patch("route.default_bpp", return_value=desktop), patch("income.default_bpp", return_value=desktop)):
                self.assertEqual([r["id"] for r in list_runs(companion=root / "missing.db")], ["pc", "mobile"])
                data = load_route("mobile", companion=root / "missing.db", catalog={"tool":{"name":"工具"}})
                self.assertIn("手机（Android）", data["meta"])
                self.assertTrue(data["source_url"].endswith("/records/mobile"))
                fight, = data["days"][0]["fights"]
                self.assertEqual((fight["result"], fight["duration_s"]), ("loss", 2))
                self.assertEqual(fight["items"], [])
                self.assertEqual([(c["name"], c["slot"], c["span"]) for c in fight["stash"]], [("工具", 3, 2)])
                self.assertEqual(load_income("mobile", catalog={}), dict(ledger, day_openings={1: 15}))
