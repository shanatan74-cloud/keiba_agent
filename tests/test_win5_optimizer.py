"""Unit tests for win5_optimizer.py (balanced/max_hit/max_ev, carryover, dedup, torigami)."""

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
    / "win5_optimizer.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("win5_optimizer", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["win5_optimizer"] = module
    spec.loader.exec_module(module)
    return module


w5o = _load_module()


def _sample_legs():
    return [
        {
            "leg_no": 1,
            "label": "WIN1 混戦",
            "candidates": [
                {"horse_no": 1, "name": "A1", "est_win_prob": 0.22, "win_odds": 3.0},
                {"horse_no": 4, "name": "A2(妙味)", "est_win_prob": 0.16, "win_odds": 15.0},
                {"horse_no": 7, "name": "A3", "est_win_prob": 0.12, "win_odds": 10.0},
            ],
        },
        {
            "leg_no": 2,
            "label": "WIN2 標準",
            "candidates": [
                {"horse_no": 3, "name": "B1", "est_win_prob": 0.28, "win_odds": 2.8},
                {"horse_no": 5, "name": "B2(妙味)", "est_win_prob": 0.18, "win_odds": 10.0},
                {"horse_no": 9, "name": "B3", "est_win_prob": 0.11, "win_odds": 14.0},
            ],
        },
        {
            "leg_no": 3,
            "label": "WIN3 堅め",
            "candidates": [
                {"horse_no": 2, "name": "C1", "est_win_prob": 0.45, "win_odds": 1.6},
                {"horse_no": 6, "name": "C2", "est_win_prob": 0.15, "win_odds": 12.0},
            ],
        },
        {
            "leg_no": 4,
            "label": "WIN4 混戦",
            "candidates": [
                {"horse_no": 8, "name": "D1", "est_win_prob": 0.20, "win_odds": 3.5},
                {"horse_no": 10, "name": "D2(妙味)", "est_win_prob": 0.15, "win_odds": 16.0},
                {"horse_no": 12, "name": "D3", "est_win_prob": 0.12, "win_odds": 12.0},
            ],
        },
        {
            "leg_no": 5,
            "label": "WIN5 本命",
            "candidates": [
                {"horse_no": 11, "name": "E1", "est_win_prob": 0.42, "win_odds": 1.8},
                {"horse_no": 14, "name": "E2", "est_win_prob": 0.14, "win_odds": 11.0},
            ],
        },
    ]


class Win5OptimizerTestCase(unittest.TestCase):
    def test_balanced_max_hit_and_max_ev_modes(self) -> None:
        legs = _sample_legs()
        res_bal = w5o.optimize_win5({"budget": 5000, "mode": "balanced", "legs": legs})
        self.assertTrue(res_bal["budget_ok"])
        self.assertLessEqual(res_bal["total_stake"], 5000)
        self.assertEqual(res_bal["errors"], [])
        self.assertGreater(res_bal["hit_probability"], 0.0)
        self.assertGreater(res_bal["portfolio_ev"], 0.0)

        res_hit = w5o.optimize_win5({"budget": 5000, "mode": "max_hit", "legs": legs})
        res_ev = w5o.optimize_win5({"budget": 5000, "mode": "max_ev", "legs": legs})
        self.assertGreaterEqual(res_hit["hit_probability"], res_ev["hit_probability"])
        self.assertGreaterEqual(res_ev["portfolio_ev"], res_hit["portfolio_ev"])

    def test_carryover_boosts_ev_and_caps_6oku(self) -> None:
        legs = _sample_legs()
        base = w5o.optimize_win5({"budget": 3600, "mode": "balanced", "carryover_yen": 0, "legs": legs})
        co = w5o.optimize_win5(
            {
                "budget": 3600,
                "mode": "balanced",
                "carryover_yen": 300_000_000,
                "estimated_pool_yen": 600_000_000,
                "legs": legs,
            }
        )
        self.assertGreater(co["effective_payout_rate"], base["effective_payout_rate"])
        self.assertGreater(co["portfolio_ev"], base["portfolio_ev"])

        # Longshot payout cap check (6億円上限)
        long_legs = [
            {"leg_no": k, "candidates": [{"horse_no": 1, "name": "超穴", "est_win_prob": 0.02, "win_odds": 200.0}]}
            for k in range(1, 6)
        ]
        capped = w5o.optimize_win5({"budget": 1000, "mode": "balanced", "legs": long_legs})
        self.assertEqual(capped["max_estimated_payout"], 600_000_000)
        self.assertEqual(capped["capped_6oku_combos"], 1)

    def test_multi_formation_deduplication_and_budget_strict_cli(self) -> None:
        legs = _sample_legs()
        plan = {
            "budget": 2000,
            "mode": "manual",
            "legs": legs,
            "formations": [
                {"name": "本線A", "leg_picks": [[1, 4], [3, 5], [2], [8, 10], [11]]},  # 8 combos
                {"name": "穴目B", "leg_picks": [[4], [3], [2], [8, 10], [11, 14]]},     # 4 combos (2 overlap with A!)
            ],
        }
        res = w5o.optimize_win5(plan)
        self.assertTrue(res["budget_ok"])
        self.assertEqual(res["raw_combos_before_dedup"], 12)
        self.assertEqual(res["duplicate_combos_removed"], 2)
        self.assertEqual(res["total_combos"], 10)
        self.assertEqual(res["total_stake"], 1000)

        # Exceed budget with --strict should exit 1
        over = dict(plan, budget=500)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--stdin", "--format", "json", "--strict"],
            input=json.dumps(over, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 1)
        out = json.loads(proc.stdout)
        self.assertFalse(out["budget_ok"])
        self.assertTrue(any("超過" in w for w in out["warnings"]))

    def test_torigami_combo_warning(self) -> None:
        # Huge budget + super chalk combo yields torigami warning
        chalk_legs = [
            {
                "leg_no": k,
                "candidates": [
                    {"horse_no": 1, "name": f"鉄板{k}", "est_win_prob": 0.70, "win_odds": 1.2, "selected": True},
                    {"horse_no": 2, "name": f"対抗{k}", "est_win_prob": 0.15, "win_odds": 5.0, "selected": True},
                ],
            }
            for k in range(1, 6)
        ]
        res = w5o.optimize_win5({"budget": 5000, "mode": "manual", "legs": chalk_legs})
        # 2^5 = 32 combos -> 3,200 yen stake; all-chalk payout ~ 70 / (0.667^5) ~ 530 yen < 3,200
        self.assertGreater(res["torigami_combo_count"], 0)
        self.assertTrue(any("トリガミ" in w for w in res["warnings"]))
        md = w5o.format_markdown(res)
        self.assertIn("WIN5 フォーメーション最適化結果", md)
        self.assertIn("買目点数構成", md)


if __name__ == "__main__":
    unittest.main()
