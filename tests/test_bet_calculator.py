"""Unit tests for bet_calculator.py."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / ".agents"
    / "plugins"
    / "keiba-predictor"
    / "skills"
    / "keiba-prediction"
    / "scripts"
    / "bet_calculator.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("bet_calculator", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["bet_calculator"] = module
    spec.loader.exec_module(module)
    return module


bet_calculator = _load_module()


class BetCalculatorTestCase(unittest.TestCase):
    def test_manual_valid_calculation_and_synthetic_odds(self) -> None:
        plan = {
            "budget": 10000,
            "allocation_mode": "manual",
            "tickets": [
                {"type": "馬連", "selection": "3-7", "odds": 5.0, "stake": 4000, "note": "本線"},
                {"type": "馬連", "selection": "3-10", "odds": 10.0, "stake": 3000, "note": "対抗"},
                {"type": "馬連", "selection": "7-10", "odds": 20.0, "stake": 2000, "note": "押さえ"},
            ],
        }
        res = bet_calculator.evaluate_bet_plan(plan)
        self.assertTrue(res["budget_ok"])
        self.assertEqual(res["total_stake"], 9000)
        self.assertEqual(res["remaining_budget"], 1000)
        # 1 / (1/5 + 1/10 + 1/20) = 1 / 0.35 = 2.857 -> 2.86
        self.assertEqual(res["synthetic_odds"], 2.86)
        self.assertFalse(res["is_synthetic_torigami"])
        self.assertFalse(res["has_any_torigami"])
        self.assertEqual(res["errors"], [])

    def test_budget_exceeded_detection_and_strict_cli(self) -> None:
        plan = {
            "budget": 5000,
            "allocation_mode": "manual",
            "tickets": [
                {"type": "単勝", "selection": "5", "odds": 4.2, "stake": 3000},
                {"type": "馬連", "selection": "5-8", "odds": 8.5, "stake": 3000},
            ],
        }
        res = bet_calculator.evaluate_bet_plan(plan)
        self.assertFalse(res["budget_ok"])
        self.assertEqual(res["total_stake"], 6000)
        self.assertEqual(res["remaining_budget"], -1000)
        self.assertTrue(any("超過" in w for w in res["warnings"]))

        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--stdin", "--format", "json", "--strict"],
            input=json.dumps(plan, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 1)
        cli_json = json.loads(proc.stdout)
        self.assertFalse(cli_json["budget_ok"])

    def test_equal_allocation_mode_rounds_to_100(self) -> None:
        plan = {
            "budget": 5000,
            "allocation_mode": "equal",
            "tickets": [
                {"type": "ワイド", "selection": "1-4", "odds": 4.0},
                {"type": "ワイド", "selection": "1-9", "odds": 6.0},
                {"type": "ワイド", "selection": "4-9", "odds": 12.0},
            ],
        }
        res = bet_calculator.evaluate_bet_plan(plan)
        self.assertTrue(res["budget_ok"])
        stakes = [t["stake"] for t in res["tickets"]]
        self.assertEqual(stakes, [1600, 1600, 1600])
        self.assertEqual(res["total_stake"], 4800)
        self.assertEqual(res["remaining_budget"], 200)
        self.assertTrue(any("複数的中" in w for w in res["warnings"]))

    def test_dutch_allocation_mode_balances_returns_within_budget(self) -> None:
        plan = {
            "budget": 10000,
            "allocation_mode": "dutch",
            "tickets": [
                {"type": "馬連", "selection": "2-5", "odds": 3.5, "note": "本線"},
                {"type": "馬連", "selection": "2-8", "odds": 7.0, "note": "対抗"},
                {"type": "馬連", "selection": "2-11", "odds": 14.0, "note": "穴"},
            ],
        }
        res = bet_calculator.evaluate_bet_plan(plan)
        self.assertTrue(res["budget_ok"])
        self.assertLessEqual(res["total_stake"], 10000)
        self.assertGreater(res["total_stake"], 9000)
        for t in res["tickets"]:
            self.assertEqual(t["stake"] % 100, 0)
            self.assertGreaterEqual(t["stake"], 100)
            self.assertFalse(t["is_torigami"])
        # Expected returns should be reasonably balanced around ~20,000
        returns = [t["expected_return"] for t in res["tickets"]]
        self.assertLess(max(returns) - min(returns), 3500)

    def test_torigami_and_synthetic_torigami_detection(self) -> None:
        plan = {
            "budget": 3000,
            "allocation_mode": "manual",
            "tickets": [
                {"type": "複勝", "selection": "1", "odds": 1.3, "stake": 1000},
                {"type": "複勝", "selection": "2", "odds": 1.5, "stake": 1000},
                {"type": "複勝", "selection": "3", "odds": 2.0, "stake": 1000},
            ],
        }
        res = bet_calculator.evaluate_bet_plan(plan)
        self.assertTrue(res["budget_ok"])
        self.assertTrue(res["is_synthetic_torigami"])
        self.assertLess(res["synthetic_odds"], 1.0)
        self.assertTrue(res["has_any_torigami"])
        self.assertTrue(any("合成オッズ" in w for w in res["warnings"]))
        self.assertTrue(any("トリガミ" in w for w in res["warnings"]))

    def test_edge_cases_and_markdown_output(self) -> None:
        # Non-100-yen stake warning
        non_100 = bet_calculator.evaluate_bet_plan(
            {
                "budget": 1000,
                "allocation_mode": "manual",
                "tickets": [{"type": "単勝", "selection": "1", "odds": 3.0, "stake": 550}],
            }
        )
        self.assertTrue(non_100["budget_ok"])
        self.assertTrue(any("100円単位" in w for w in non_100["warnings"]))

        # Invalid odds <= 1.0
        bad_odds = bet_calculator.evaluate_bet_plan(
            {
                "budget": 1000,
                "allocation_mode": "manual",
                "tickets": [{"type": "単勝", "selection": "1", "odds": 1.0, "stake": 500}],
            }
        )
        self.assertFalse(bad_odds["budget_ok"])
        self.assertTrue(bad_odds["errors"])

        # Empty tickets
        empty_tickets = bet_calculator.evaluate_bet_plan(
            {"budget": 1000, "allocation_mode": "equal", "tickets": []}
        )
        self.assertFalse(empty_tickets["budget_ok"])
        self.assertTrue(empty_tickets["errors"])

        # Insufficient budget for ticket count
        low_budget = bet_calculator.evaluate_bet_plan(
            {
                "budget": 200,
                "allocation_mode": "dutch",
                "tickets": [
                    {"type": "馬連", "selection": "1-2", "odds": 5.0},
                    {"type": "馬連", "selection": "1-3", "odds": 6.0},
                    {"type": "馬連", "selection": "1-4", "odds": 7.0},
                ],
            }
        )
        self.assertFalse(low_budget["budget_ok"])
        self.assertTrue(low_budget["errors"])

        # Markdown formatting check
        valid_res = bet_calculator.evaluate_bet_plan(
            {
                "budget": 5000,
                "allocation_mode": "dutch",
                "tickets": [
                    {"type": "馬連", "selection": "1-2", "odds": 5.0, "note": "本線"},
                    {"type": "馬連", "selection": "1-3", "odds": 10.0, "note": "押さえ"},
                ],
            }
        )
        md = bet_calculator.format_markdown(valid_res)
        self.assertIn("| 券種 | 買い目 | 想定オッズ |", md)
        self.assertIn("合成オッズ", md)
        self.assertIn("合計投資額 / 予算", md)

    def test_ev_and_fractional_kelly_allocation(self) -> None:
        plan = {
            "budget": 10000,
            "allocation_mode": "kelly",
            "kelly_fraction": 0.25,
            "tickets": [
                {"type": "馬連", "selection": "11-12", "odds": 7.5, "est_prob": 0.20, "note": "期待値◎"},
                {"type": "3連複", "selection": "4-11-12", "odds": 48.2, "est_prob": 0.04, "note": "中穴"},
                {"type": "3連単", "selection": "11->12->4", "odds": 122.4, "est_prob": 0.015, "note": "重複ブースト"},
                {"type": "ワイド", "selection": "1-2", "odds": 4.0, "est_prob": 0.15, "note": "EV不足"},
            ],
        }
        res = bet_calculator.evaluate_bet_plan(plan)
        self.assertTrue(res["budget_ok"])
        self.assertLessEqual(res["total_stake"], 10000)
        self.assertEqual(res["tickets"][3]["stake"], 0)
        self.assertGreater(res["tickets"][0]["stake"], 0)
        self.assertGreater(res["portfolio_ev"], 1.0)
        self.assertTrue(any("期待値(EV)基準未達" in w for w in res["warnings"]))
        md = bet_calculator.format_markdown(res)
        self.assertIn("推定確率 | EV", md)

    def test_trifecta_requirement_and_trio_overlap_allowed(self) -> None:
        good_plan = {
            "budget": 3000,
            "allocation_mode": "manual",
            "tickets": [
                {"type": "馬連", "selection": "11-12", "odds": 7.5, "stake": 1500},
                {"type": "3連複", "selection": "4-11-12", "odds": 48.2, "stake": 1000},
                {"type": "3連単", "selection": "11->12->4", "odds": 122.4, "stake": 500},
            ],
        }
        res = bet_calculator.evaluate_bet_plan(good_plan, require_trifecta=True)
        self.assertTrue(res["budget_ok"])
        self.assertEqual(res["trifecta_count"], 1)
        self.assertEqual(len(res["trio_trifecta_overlaps"]), 1)
        self.assertTrue(any("重複を許容" in n for n in res["notes"]))

        # Missing trifecta must fail when require_trifecta=True
        missing_tri = {
            "budget": 3000,
            "allocation_mode": "manual",
            "tickets": [{"type": "馬連", "selection": "11-12", "odds": 7.5, "stake": 3000}],
        }
        bad = bet_calculator.evaluate_bet_plan(missing_tri, require_trifecta=True)
        self.assertFalse(bad["budget_ok"])
        self.assertTrue(any("3連単" in e for e in bad["errors"]))

        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--stdin", "--format", "json", "--strict", "--require-trifecta"],
            input=json.dumps(missing_tri, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 1)

    def test_probability_sum_overconfidence_and_return_range_warnings(self) -> None:
        plan = {
            "budget": 3000,
            "allocation_mode": "manual",
            "tickets": [
                {"type": "単勝", "selection": "1", "odds": 2.0, "stake": 1000, "est_prob": 0.60},
                {"type": "単勝", "selection": "2", "odds": 10.0, "stake": 1000, "est_prob": 0.45},
                {"type": "馬連", "selection": "1-2", "odds": 12.0, "stake": 1000, "est_prob": 0.10},
            ],
        }
        res = bet_calculator.evaluate_bet_plan(plan)
        self.assertTrue(res["budget_ok"])
        self.assertEqual(res["min_hit_return"], 2000)
        self.assertEqual(res["max_hit_return"], 12000)
        self.assertTrue(any("100%超" in w for w in res["warnings"]))
        self.assertTrue(any("オーバーコンフィデンス" in w for w in res["warnings"]))
        md = bet_calculator.format_markdown(res)
        self.assertIn("単発的中時払戻レンジ", md)
        self.assertIn("2,000円 〜 12,000円", md)


if __name__ == "__main__":
    unittest.main()
