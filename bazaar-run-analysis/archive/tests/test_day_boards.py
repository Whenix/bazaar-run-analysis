"""The links must follow the actual PvP opening rather than the settlement."""

from base64 import urlsafe_b64decode
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import archive
from day_boards import boards_for_run, encode_board, replay_stash


def card(slot, **attrs):
    return dict(type="Item", size="Small", template_id="same", tier="Gold", enchant="Toxic",
                socket=f"Socket_{slot}", attributes=attrs, instance_id="private")


class DayBoards(unittest.TestCase):
    def test_stash_requires_a_matching_battle_and_unambiguous_slots(self):
        item = dict(Type="Item", Section="Stash", Socket="Socket_8", Size="Medium",
                    InstanceId="private", TemplateId="same", Tier="Silver")
        replay = dict(BattleId="ok", PlayerStash=[item])
        self.assertIsNone(replay_stash(replay, "other"))
        self.assertIsNone(replay_stash(dict(BattleId="ok"), "ok"))
        for bad in [None, [None], [item, item], [dict(item, Section="Hand")], [dict(item, Socket="Socket_9")]]:
            self.assertIsNone(replay_stash(dict(replay, PlayerStash=bad), "ok"))
        self.assertEqual(replay_stash(dict(replay, PlayerStash=[]), "ok"), [])
        self.assertEqual(replay_stash(replay, "ok")[0]["instance_id"], "private")
        for stash in [None, [card(0, DamageAmount=float("nan"))], [card(0, CooldownMax="bad")]]:
            data = json.loads(urlsafe_b64decode(encode_board(7, [card(1)], [], {}, stash=stash)))
            self.assertEqual(len(data["items"]), 1)
            self.assertNotIn("bag", data)
        self.assertEqual(json.loads(urlsafe_b64decode(encode_board(7, [], [], {}, stash=[])))["bag"], [])

    def test_order_copies_empty_slots_skill_tiers_and_opening_stats(self):
        hand = [card(4, CooldownMax=3799, AmmoMax=6, Ammo=4, PoisonApplyAmount=9, CritChance=105),
                dict(type="SocketEffect"), card(1, CooldownMax=0, AmmoMax=0, ShieldApplyAmount=77)]
        skills = [dict(template_id="skill", tier="Diamond", type="Skill")]
        encoded = encode_board(7, hand, skills, dict(seconds=8.6))
        opening = json.loads(urlsafe_b64decode(encoded))
        self.assertEqual(opening["day"], 7)
        self.assertNotIn("private", str(opening))
        self.assertEqual(opening["items"], [
            ["same", "gold", dict(shield=77, cd=0), "Toxic", 1, 1],
            ["same", "gold", dict(poison=9, cd=3.799, ammo=4, crit=105), "Toxic", 4, 1],
        ])
        self.assertEqual(opening["skills"], [["skill", "diamond"]])
        self.assertEqual(opening["cfg"]["seconds"], 8.6)

    def test_optional_types_follow_each_copy_and_exclude_non_game_fields(self):
        hand = [
            dict(card(4), tags=["Tool", "Core", "Food", "Core", "private", "Food2", "伤害", None, {}]),
            dict(card(0), tags=["Tool"]),
            dict(card(1), tags=[]),
            dict(card(2), tags="Weapon"),
            dict(card(3), tags=[False, "Unknown", "Tech/Tool"]),
        ]
        opening = json.loads(urlsafe_b64decode(encode_board(13, hand, [], {})))
        self.assertEqual(opening["v"], 1)
        self.assertEqual([row[6:] for row in opening["items"]], [
            [["Tool"]], [], [], [], [["Tool", "Core", "Food"]],
        ])
        self.assertNotIn("private", str(opening))

    def test_missing_and_confirmed_empty_are_different(self):
        data = encode_board(3, [], [], {}, stash=[card(1)], labels={"same": "探险券", "unused": "无关"})
        self.assertEqual(json.loads(urlsafe_b64decode(data))["labels"], {"same": "探险券"})
        self.assertIsNone(encode_board(4, None, None, {}))
        self.assertIsNone(encode_board(4, [card(1), card(1)], [], {}))
        self.assertEqual(json.loads(urlsafe_b64decode(encode_board(4, [], [], {})))["items"], [])
        self.assertIsNone(json.loads(urlsafe_b64decode(encode_board(4, [card(0)], None, {})))["skills"])

    def test_only_same_run_day_hour_and_local_pvp_use_the_recorded_board(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bpp.db"
            db = sqlite3.connect(path)
            try:
                db.executescript("""
                    CREATE TABLE battles (battle_id, run_id, source, combat_kind, day, hour);
                    CREATE TABLE battle_snapshots (battle_id, player_hand_json, player_skills_json);
                    INSERT INTO battles VALUES
                    ('a','other','LOCAL','PVPCombat',3,6), ('b','test','GHOST','PVPCombat',3,6),
                    ('c','test','LOCAL','PVECombat',3,6), ('d','test','LOCAL','PVPCombat',3,4),
                    ('e','test','LOCAL','PVPCombat',3,6), ('f','test','LOCAL','PVPCombat',5,6);
                """)
                for i, bid in enumerate("abcdef"):
                    hand = json.dumps(dict(status="Captured", items=[card(i)]))
                    db.execute("INSERT INTO battle_snapshots VALUES(?,?,?)",
                               (bid, hand, json.dumps(dict(status="CapturedEmpty", items=[]))))
                db.commit()
            finally:
                db.close()
            days = [dict(day=3, fights=[dict(kind="PVP", hour=6, duration_s=5.25)])]
            with patch("day_boards.default_bpp", return_value=path):
                records = boards_for_run("test", days, {"bpp"}, None)
            self.assertEqual(list(records), ["3"])
            opening = json.loads(urlsafe_b64decode(records["3"]))
            self.assertEqual(opening["items"][0][4], 4)
            self.assertEqual(opening["cfg"], {"seconds": 5.25})
            self.assertEqual(opening["skills"], [])
            self.assertNotIn("bag", opening)
            copy = dict(Type="Item", Section="Stash", Size="Small", TemplateId="same", Tier="Diamond",
                        Name="private name", Tags=["Tech", "private"], Attributes=dict(CooldownMax=6790))
            replay = dict(BattleId="e", PlayerStash=[
                dict(copy, Socket="Socket_9", InstanceId="private 1"),
                dict(copy, Socket="Socket_0", InstanceId="private 2", Enchant="Deadly", Size="Medium",
                     Attributes=dict(CooldownMax=4850, CritChance=50, DamageAmount=32, BuyPrice=8)),
            ])
            with patch("day_boards.default_bpp", return_value=path), patch("day_boards.read_replay", return_value=replay):
                data = json.loads(urlsafe_b64decode(boards_for_run("test", days, {"bpp"}, None)["3"]))
            self.assertEqual(data.pop("bag"), [
                ["same", "diamond", dict(cd=4.85, crit=50, damage=32), "Deadly", 0, 2, ["Tech"]],
                ["same", "diamond", dict(cd=6.79), "", 9, 1, ["Tech"]],
            ])
            self.assertEqual(data, opening)
            self.assertEqual(archive.archived_boards(tmp, "missing"), {})
