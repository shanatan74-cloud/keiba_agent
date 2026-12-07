"""Unit tests for evaluate_results.py (settlement, ordered vs unordered, ROI & Brier PDCA)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / ".agents"
    / "plugins"
    / "keiba-predictor"
    / "skills"
    / "keiba-prediction"
    / "scripts"
    / "evaluate_results.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("evaluate_results", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["evaluate_results"] = module
    spec.loader.exec_module(module)
    return module


er = _load_module()


MOCK_RESULT_HTML = """
<html><body>
<div class="RaceName">チャンピオンズC</div>
<div class="RaceData01">15:40発走 /<span> ダ1800m</span> 左 / <span class="Item04">重</span></div>
<table class="RaceTable01">
<thead><tr><th>着順</th><th>枠</th><th>馬番</th><th>馬名</th><th>性齢</th><th>斤量</th><th>騎手</th><th>タイム</th><th>着差</th><th>人気</th><th>オッズ</th><th>後3F</th><th>通過</th><th>厩舎</th><th>馬体重</th></tr></thead>
<tbody>
<tr><td>1</td><td>6</td><td>11</td><td>ミッキーファイト</td><td>牡5</td><td>58</td><td>戸崎</td><td>1:50.0</td><td></td><td>1</td><td>1.9</td><td>35.8</td><td>5-3-3-6</td><td>美浦</td><td>556(+4)</td></tr>
<tr><td>2</td><td>6</td><td>12</td><td>ウィルソンテソーロ</td><td>牡7</td><td>58</td><td>川田</td><td>1:50.1</td><td>クビ</td><td>4</td><td>8.9</td><td>35.5</td><td>8-8-8-7</td><td>美浦</td><td>486(-1)</td></tr>
<tr><td>3</td><td>2</td><td>4</td><td>パイロマンサー</td><td>牡3</td><td>57</td><td>ルメール</td><td>1:50.4</td><td>1.3/4</td><td>7</td><td>23.8</td><td>36.1</td><td>2-2-2-2</td><td>栗東</td><td>522(+1)</td></tr>
</tbody>
</table>
<table>
<tr class="Tansho"><th>単勝</th><td class="Result"><div><span>11</span></div></td><td class="Payout"><span>190円</span></td><td class="Ninki"><span>1人気</span></td></tr>
<tr class="Fukusho"><th>複勝</th><td class="Result"><div><span>11</span></div><div><span></span></div><div><span>12</span></div><div><span>4</span></div></td><td class="Payout"><span>120円<br />200円<br />410円</span></td><td class="Ninki"><span>1人気</span><span>3人気</span><span>7人気</span></td></tr>
<tr class="Wakuren"><th>枠連</th><td class="Result"><ul><li><span>6</span></li><li><span>6</span></li></ul></td><td class="Payout"><span>740円</span></td><td class="Ninki"><span>3人気</span></td></tr>
<tr class="Umaren"><th>馬連</th><td class="Result"><ul><li><span>11</span></li><li><span>12</span></li></ul></td><td class="Payout"><span>750円</span></td><td class="Ninki"><span>3人気</span></td></tr>
<tr class="Wide"><th>ワイド</th><td class="Result"><ul><li><span>11</span></li><li><span>12</span></li></ul><ul><li><span>4</span></li><li><span>11</span></li></ul><ul><li><span>4</span></li><li><span>12</span></li></ul></td><td class="Payout"><span>320円<br />860円<br />2,280円</span></td><td class="Ninki"><span>2人気</span><span>7人気</span><span>23人気</span></td></tr>
<tr class="Umatan"><th>馬単</th><td class="Result"><ul><li><span>11</span></li><li><span>12</span></li></ul></td><td class="Payout"><span>940円</span></td><td class="Ninki"><span>2人気</span></td></tr>
<tr class="Fuku3"><th>3連複</th><td class="Result"><ul><li><span>4</span></li><li><span>11</span></li><li><span>12</span></li></ul></td><td class="Payout"><span>4,820円</span></td><td class="Ninki"><span>12人気</span></td></tr>
<tr class="Tan3"><th>3連単</th><td class="Result"><ul><li><span>11</span></li><li><span>12</span></li><li><span>4</span></li></ul></td><td class="Payout"><span>12,240円</span></td><td class="Ninki"><span>25人気</span></td></tr>
</table>
</body></html>
"""


class EvaluateResultsTestCase(unittest.TestCase):
    def test_parse_all_eight_payouts_and_ordered_vs_unordered_settlement(self) -> None:
        parsed = er.parse_race_result_html(MOCK_RESULT_HTML, "202607040211")
        self.assertTrue(parsed["settled"])
        self.assertEqual(parsed["winner_horse_no"], 11)
        self.assertEqual(parsed["top3_horse_nos"], [11, 12, 4])
        self.assertEqual(len(parsed["payouts"]["複勝"]), 3)
        self.assertEqual(len(parsed["payouts"]["ワイド"]), 3)

        # Unordered 3連複 matches regardless of order
        trio_hit = er.settle_ticket({"type": "3連複", "selection": "12-4-11", "stake": 300}, parsed["payouts"])
        self.assertTrue(trio_hit["hit"])
        self.assertEqual(trio_hit["actual_return"], 14460)

        # Ordered 3連単 requires exact order
        tri_miss = er.settle_ticket({"type": "3連単", "selection": "12->11->4", "stake": 100}, parsed["payouts"])
        self.assertFalse(tri_miss["hit"])
        self.assertEqual(tri_miss["actual_return"], 0)

        tri_hit = er.settle_ticket({"type": "3連単", "selection": "11->12->4", "stake": 100}, parsed["payouts"])
        self.assertTrue(tri_hit["hit"])
        self.assertEqual(tri_hit["actual_return"], 12240)

        # Wide pair order insensitive
        wide_hit = er.settle_ticket({"type": "ワイド", "selection": "12-4", "stake": 300}, parsed["payouts"])
        self.assertTrue(wide_hit["hit"])
        self.assertEqual(wide_hit["actual_return"], 6840)

    def test_record_settle_and_cumulative_summary(self) -> None:
        parsed = er.parse_race_result_html(MOCK_RESULT_HTML, "202607040211")
        with tempfile.TemporaryDirectory() as tmpdir:
            hist_file = Path(tmpdir) / "predictions.jsonl"
            rec = {
                "race_id": "202607040211",
                "race_name": "チャンピオンズC",
                "going": "重",
                "marks": {"◎": 12, "▲": 11, "☆": 4},
                "est_probs": {"11": 0.35, "12": 0.18, "4": 0.06},
                "budget": 1000,
                "tickets": [
                    {"type": "馬連", "selection": "11-12", "stake": 600},
                    {"type": "3連複", "selection": "4-11-12", "stake": 300},
                    {"type": "3連単", "selection": "11->12->4", "stake": 100},
                ],
            }
            er.record_prediction(rec, hist_file)
            records = er.load_history(hist_file)
            self.assertEqual(len(records), 1)

            settlement = er.evaluate_prediction_record(records[0], parsed)
            records[0]["settlement"] = settlement
            er.save_history(hist_file, records)

            summary = er.summarize_history(er.load_history(hist_file))
            self.assertEqual(summary["settled_races"], 1)
            self.assertEqual(summary["total_stake"], 1000)
            self.assertEqual(summary["total_return"], 4500 + 14460 + 12240)
            self.assertGreater(summary["cumulative_roi_pct"], 3000.0)
            self.assertIsNotNone(summary["avg_brier_score"])
            self.assertEqual(summary["by_mark"]["▲"]["win"], 1)
            self.assertEqual(summary["by_mark"]["◎"]["top2"], 1)
            self.assertEqual(summary["by_mark"]["☆"]["top3"], 1)

    def test_win5_record_settle_and_summary_e2e(self) -> None:
        win5_res = {
            "target_date": "2026-12-06",
            "winning_horse_nos": [4, 3, 9, 1, 11],
            "winning_popularities": [11, 1, 3, 3, 1],
            "payout_yen": 2_847_590,
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            w5_hist = Path(tmpdir) / "win5_predictions.jsonl"
            rec_hit = {
                "target_date": "20261206",
                "formations": [{"name": "本線", "leg_picks": [[4, 2], [3], [9], [1, 8], [11]]}],
                "legs": [
                    {"est_win_probs": {"4": 0.15, "2": 0.25}},
                    {"est_win_probs": {"3": 0.30}},
                    {"est_win_probs": {"9": 0.22}},
                    {"est_win_probs": {"1": 0.20, "8": 0.20}},
                    {"est_win_probs": {"11": 0.45}},
                ],
            }
            rec_miss = {
                "target_date": "2026-12-13",
                "formations": [{"name": "惜敗", "leg_picks": [[4], [3], [9], [1], [12]]}],
                "legs": [{"est_win_probs": {"4": 0.2}} for _ in range(5)],
            }
            er.record_win5_prediction(rec_hit, w5_hist)
            er.record_win5_prediction(rec_miss, w5_hist)
            records = er.load_history(w5_hist)
            self.assertEqual(len(records), 2)

            records[0]["settlement"] = er.evaluate_win5_record(records[0], win5_res)
            records[1]["settlement"] = er.evaluate_win5_record(
                records[1],
                {"target_date": "2026-12-13", "winning_horse_nos": [4, 3, 9, 1, 11], "payout_yen": 1_000_000},
            )
            er.save_history(w5_hist, records)

            summary = er.summarize_win5_history(er.load_history(w5_hist))
            self.assertEqual(summary["settled_events"], 2)
            self.assertEqual(summary["win5_hits"], 1)
            self.assertEqual(summary["near_miss_4_of_5"], 1)
            self.assertEqual(summary["total_stake"], 500)  # 400 + 100
            self.assertEqual(summary["total_return"], 2_847_590)
            self.assertEqual(summary["per_leg_hit_rate_pct"]["WIN1"], 100.0)
            self.assertEqual(summary["per_leg_hit_rate_pct"]["WIN5"], 50.0)
            self.assertIsNotNone(summary["avg_brier_score"])
            md = er.format_win5_summary_markdown(summary)
            self.assertIn("WIN5 通算パフォーマンス＆回収率サマリー", md)


if __name__ == "__main__":
    unittest.main()
