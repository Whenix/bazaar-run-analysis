from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from paths import ANALYSIS_SCRIPTS
sys.path.append(str(ANALYSIS_SCRIPTS))
from skill_rewards import skill_observer


class SkillRewards(unittest.TestCase):
    def test_acquisition_merge_and_reconnection(self):
        catalog = {"host": {"name": "扎拉"}, "voucher": {"name": "技能兑换券"},
                   "a": {"type": "skill", "name": "灼烧遏制"}, "b": {"type": "skill", "name": "敏捷护盾"}}
        observe, apply = skill_observer(catalog)

        def send(ops, offers=(), command=None, args=None):
            update = [ops, None, None, None, [12, 2], [2, "host", None, None, list(offers)]]
            observe([3, [update]], dict(command=command, command_args=args or {}), ops)

        send([(1, ["s1", "a", 1]), (1, ["s2", "b", 1])], ["s1", "s2"])
        send([(6, ["s1", 0]), (21, ["s1", 0])], command="SendSelectSkill", args={"id": "s1"})
        send([(1, ["copy", "a", 1]), (1, ["ticket", "voucher", 0])], ["copy"])
        send([(6, ["s1", 0]), (4, ["copy", "s1", 2, None])], command="SendSelectSkill", args={"id": "copy"})
        send([(7, ["ticket", 2]), (21, ["grant", 0]), (8, ["grant", "b", 1, 0, None, None])],
             command="SendSellCard", args={"cardId": "ticket"})
        send([(21, ["duplicate", 0]), (8, ["duplicate", "a", 1, 0, None, None])], command="SendInitializeRun")
        send([(1, ["skip", "b", 1])], ["skip"])
        send([(2, ["skip", 0])], command="SendExitSelection")
        result = {"gains": [dict(id="copy", name="灼烧遏制")], "effects": [], "origins": {}}
        apply(result)
        apply(result)
        self.assertEqual([(x["id"], x["name"]) for x in result["gains"]], [("s1", "灼烧遏制"), ("grant", "敏捷护盾")])
        self.assertEqual(result["origins"]["grant"]["method"], "出售技能兑换券时获得")
        self.assertEqual(result["effects"], [dict(day=12, hour=2, name="灼烧遏制升至黄金", source="扎拉")])


if __name__ == "__main__":
    unittest.main()
