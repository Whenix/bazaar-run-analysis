import json
import sys
import unittest
from io import StringIO
from pathlib import Path
from contextlib import nullcontext, redirect_stdout
from tempfile import TemporaryDirectory
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/coach"))
from review import SignInRequired, declines, describe, get_review, main, target


def decision(tag, before, delta, hour):
    return dict(d=4, h=hour, k="e", p=0, r=1, ok=1, wr=before, dw=delta, tag=tag,
                o=[["a", "mid", None, 2], ["b", "top", None, 1]])


class OfficialReviewTests(unittest.TestCase):
    def test_all_negative_deltas_even_outside_highlights_and_without_tags(self):
        rows, missing = declines({"hl": [0], "c": [decision(None, 70, -50, 0),
                            decision("missed_chance", 4, -10, 1),
                            decision("missed_chance", 52, -13, 2),
                            decision("masterstroke", 20, 30, 3), decision(None, 25, 0, 4)]})
        self.assertEqual(missing, 0)
        self.assertEqual([(r["hour"], r["drop"]) for r in rows], [(1, 50), (3, 13), (2, 10)])
        self.assertEqual(rows[2]["after"], 0)
        self.assertNotIn("漏算", describe(rows[0], {}))
        line = describe(rows[1], {"a": "甲", "b": "乙"})
        for text in ("第 4 天第 3 小时", "实选「甲」", "AI 一选「乙」", "52% → 39%", "13 个百分点", "漏算一手"):
            self.assertIn(text, line)

    def test_no_tag_missing_data_and_unknown_choice(self):
        self.assertEqual(declines({"c": [decision(None, 99, None, 0)]}), ([], 1))
        with self.assertRaises(ValueError):
            declines({"c": []})
        row = dict(k="p", p=-1, o=[], dw=-8, d=3, h=5, tag="new_site_tag")
        found = declines({"c": [row]})[0][0]
        self.assertIsNone(found["picked"])
        self.assertEqual(found["drop"], 8)
        self.assertIsNone(found["before"])
        self.assertIn("玩家对战", describe(found, {}))

    def test_cli_default_preserves_multiple_drops_in_the_same_hour(self):
        review = {"c": [decision(None, 44, -19, 2), decision(None, 25, -5, 2)]}
        with patch("sys.argv", ["review.py", "latest"]), patch("review.get_review", return_value=(review, "source")), \
                patch("review.site_names", return_value={}), redirect_stdout(StringIO()) as out:
            main()
        self.assertEqual(out.getvalue().count("第 4 天第 3 小时"), 2)
        self.assertIn("19 个百分点", out.getvalue())
        self.assertIn("5 个百分点", out.getvalue())

    def test_authentication_retries_same_record_after_interactive_sign_in(self):
        with patch("review.read_personal", side_effect=[SignInRequired(), ("review", "url")]) as read, \
                patch("review.sign_in") as login:
            self.assertEqual(get_review("record", "one", True), ("review", "url"))
        self.assertEqual(read.call_args_list, [call("one", active_tab=False), call("one", active_tab=False)])
        login.assert_called_once_with("https://bazaarplusplus.com/records/one")

    def test_site_export_needs_no_account_session(self):
        rid = "12345678-1234-1234-1234-123456789012"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "review.json"
            path.write_text(json.dumps({"c": [decision(None, 67, -8, 3)]}), encoding="utf-8-sig")
            with patch("sys.argv", ["review.py", rid, "--file", str(path)]), \
                    patch("review.get_review") as account, patch("review.site_names", return_value={}), \
                    redirect_stdout(StringIO()) as out:
                main()
            account.assert_not_called()
            self.assertIn("67% → 59%", out.getvalue())

    def test_share_and_private_urls(self):
        rid = "12345678-1234-1234-1234-123456789012"
        self.assertEqual(target(f"https://bazaarplusplus.com/records/{rid}?lang=zh"), ("record", rid))
        self.assertEqual(target("https://bazaarplusplus.com/r/abcdefgh"), ("share", "abcdefgh"))
        with self.assertRaises(ValueError):
            target(f"https://example.org/records/{rid}")

    def test_latest_uses_the_newest_settled_run_even_if_its_review_is_absent(self):
        called = []
        def read(path):
            called.append(path)
            if path == "runs":
                return {"runs": [{"ended_at_ms": 30, "run_id": "new:one"},
                                 {"ended_at_ms": 20, "run_id": "older"}]}
            raise ValueError("评价尚未生成")
        with patch("review.read_chrome_tab", return_value=None), patch("review.signed_in_reader", return_value=nullcontext(read)):
            with self.assertRaisesRegex(ValueError, "尚未生成"):
                get_review("record", "latest", False)
        self.assertEqual(called, ["runs", "runs/new%3Aone/review"])

    def test_open_chrome_session_reads_only_the_requested_record(self):
        payload = {"c": [decision(None, 80, -25, 1)]}
        with patch("review.read_chrome_tab", return_value=payload) as tab, patch("review.signed_in_reader") as private:
            review, source = get_review("record", "one", False, active_tab=True)
        self.assertEqual(review, payload)
        self.assertEqual(source, "https://bazaarplusplus.com/records/one")
        tab.assert_called_once_with("runs/one/review")
        private.assert_not_called()


if __name__ == "__main__":
    unittest.main()
