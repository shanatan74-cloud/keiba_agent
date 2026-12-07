"""Offline unit tests for fetch_win5_bundle.py."""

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
    / "fetch_win5_bundle.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("fetch_win5_bundle", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["fetch_win5_bundle"] = module
    spec.loader.exec_module(module)
    return module


fwb = _load_module()


MOCK_WIN5_UPCOMING_HTML = """
<html><body>
<div>2026年12月12日 WIN5</div>
<table class="RaceCommon_Table Win5_Table">
  <tr><th>先週までのキャリーオーバー</th><td><p class="CarryOver_Txt">1億2500万3000円</p></td></tr>
</table>
<table class="RaceCommon_Table Win5_Table">
  <tr><th class="W136">発売票数</th><td>-票</td><th class="W136">発売金額</th><td>-円</td></tr>
</table>
<table class="win5raceresult2">
  <tr>
    <td class="result_rank">レース</td>
    <td><a href="../race/shutuba.html?race_id=202606050310">中山10R<br>アクアラインS</a></td>
    <td><a href="../race/shutuba.html?race_id=202607040310">中京10R<br>一宮特別</a></td>
    <td><a href="../race/shutuba.html?race_id=202609050311">阪神11R<br>リゲルS</a></td>
    <td><a href="../race/shutuba.html?race_id=202606050311">中山11R<br>常総S</a></td>
    <td><a href="../race/shutuba.html?race_id=202607040311">中京11R<br>中日新聞杯</a></td>
  </tr>
</table>
</body></html>
"""

MOCK_WIN5_SETTLED_HTML = """
<html><body>
<table class="RaceCommon_Table Win5_Table">
  <tr><th class="W136">発売票数</th><td>6,630,817票</td><th class="W136">発売金額</th><td>6億6308万1700円</td></tr>
</table>
<table class="RaceCommon_Table Win5_Table">
  <tr><th>的中馬番</th><td>
    <div class="Win5_UmabanWrap fc"><ul>
      <li class="w5">4</li><li class="w5">3</li><li class="w5">9</li><li class="w5">1</li><li class="w5">11</li>
    </ul></div>
    <div class="Win5_NinkiWrap fc"><ul>
      <li><span class="disp_none">11人気</span></li>
      <li><span class="disp_none">1人気</span></li>
      <li><span class="disp_none">3人気</span></li>
      <li><span class="disp_none">3人気</span></li>
      <li><span class="disp_none">1人気</span></li>
    </ul></div>
  </td></tr>
  <tr class="Result"><th>払戻金</th><td>284万7590円</td></tr>
  <tr class="Result"><th>的中票数</th><td>163票</td></tr>
</table>
<table class="win5raceresult2">
  <tr>
    <td class="result_rank">レース</td>
    <td><a href="../race/result.html?race_id=202606050210">中山10R<br>市川S</a></td>
    <td><a href="../race/result.html?race_id=202607040210">中京10R<br>志摩特別</a></td>
    <td><a href="../race/result.html?race_id=202609050211">阪神11R<br>りんくうS</a></td>
    <td><a href="../race/result.html?race_id=202606050211">中山11R<br>ラピスラズリS</a></td>
    <td><a href="../race/result.html?race_id=202607040211">中京11R<br>チャンピオンズC</a></td>
  </tr>
  <tr><td class="result_rank">残り票数</td><td>87,399票</td><td>17,906票</td><td>1,813票</td><td>366票</td><td>163票</td></tr>
</table>
</body></html>
"""


class FetchWin5BundleTestCase(unittest.TestCase):
    def test_parse_japanese_yen(self) -> None:
        self.assertEqual(fwb.parse_japanese_yen("0円"), 0)
        self.assertEqual(fwb.parse_japanese_yen("284万7590円"), 2_847_590)
        self.assertEqual(fwb.parse_japanese_yen("6億6308万1700円"), 663_081_700)
        self.assertEqual(fwb.parse_japanese_yen("1,234,500円"), 1_234_500)
        self.assertIsNone(fwb.parse_japanese_yen("-円"))

    def test_parse_win5_upcoming_and_settled_preserves_leg_order(self) -> None:
        up = fwb.parse_win5_page_html(MOCK_WIN5_UPCOMING_HTML, "https://race.netkeiba.com/top/win5.html?idx=0")
        self.assertEqual(up["target_date"], "2026-12-12")
        self.assertEqual(up["carryover_yen"], 125_003_000)
        self.assertFalse(up["settled"])
        # Order MUST match WIN1..WIN5 appearance, NOT sorted race_id!
        self.assertEqual(
            [l["race_id"] for l in up["legs"]],
            ["202606050310", "202607040310", "202609050311", "202606050311", "202607040311"],
        )

        settled = fwb.parse_win5_page_html(
            MOCK_WIN5_SETTLED_HTML, "https://race.netkeiba.com/top/win5.html?date=20261206"
        )
        self.assertTrue(settled["settled"])
        self.assertEqual(settled["target_date"], "2026-12-06")
        self.assertEqual(settled["total_votes"], 6_630_817)
        self.assertEqual(settled["total_sales_yen"], 663_081_700)
        self.assertEqual(settled["winning_horse_nos"], [4, 3, 9, 1, 11])
        self.assertEqual(settled["winning_popularities"], [11, 1, 3, 3, 1])
        self.assertEqual(settled["payout_yen"], 2_847_590)
        self.assertEqual(settled["winning_tickets"], 163)
        self.assertEqual(settled["remaining_tickets"], [87399, 17906, 1813, 366, 163])

    def test_enrich_leg_for_win5_chaos_and_win_rates(self) -> None:
        mock_bundle = {
            "race": {"race_id": "202607040211", "race_name": "チャンピオンズC"},
            "horses": [
                {
                    "horse_no": 11,
                    "name": "ミッキーファイト",
                    "win_odds": 1.8,
                    "stats": {
                        "total_record": "[8-2-0-0]",
                        "surface_record": "[8-2-0-0]",
                        "venue_record": "[0-0-0-0] (初コース)",
                        "distance_record": "[5-0-0-0]",
                    },
                },
                {
                    "horse_no": 12,
                    "name": "ウィルソンテソーロ",
                    "win_odds": 5.0,
                    "stats": {
                        "total_record": "[2-6-2-0]",
                        "surface_record": "[2-6-2-0]",
                        "venue_record": "[0-3-0-1]",
                        "distance_record": "[2-4-0-3]",
                    },
                },
                {
                    "horse_no": 4,
                    "name": "パイロマンサー",
                    "win_odds": 12.0,
                    "stats": {
                        "total_record": "[3-1-0-2]",
                        "surface_record": "[3-1-0-2]",
                        "venue_record": "[0-0-0-0]",
                        "distance_record": "[2-1-0-0]",
                    },
                },
            ],
        }
        enriched = fwb.enrich_leg_for_win5(mock_bundle)
        ws = enriched["win5_summary"]
        self.assertTrue(ws["has_live_odds"])
        self.assertGreater(ws["top1_market_share"], 0.5)
        self.assertEqual(ws["chaos_label"], "堅め（1点突破候補）")

        h11, h12, _ = enriched["horses"]
        self.assertEqual(h11["win5_metrics"]["total_win_rate"], 0.8)
        self.assertEqual(h11["win5_metrics"]["place_minus_win_gap"], 0.2)
        # h12 has high place rate (1.0) vs low win rate (0.2) -> big 善戦 gap (0.8)
        self.assertEqual(h12["win5_metrics"]["total_win_rate"], 0.2)
        self.assertEqual(h12["win5_metrics"]["place_minus_win_gap"], 0.8)

    def test_write_split_bundle_isolates_legs_cleanly(self) -> None:
        def _mk_leg(leg_no: int, rid: str, name: str, horse_name: str):
            return {
                "win5_leg_no": leg_no,
                "win5_label": name,
                "race": {
                    "race_id": rid,
                    "race_name": name,
                    "venue": "中山",
                    "surface": "ダート",
                    "distance": 1800,
                    "turn": "右",
                    "going": "良",
                    "post_time": "15:00",
                    "field_size": 1,
                    "race_data02": "5回中山2日目",
                    "source_url": f"https://race.netkeiba.com/race/shutuba.html?race_id={rid}",
                },
                "win5_summary": {"chaos_label": "標準（1〜2頭絞り候補）", "top1_market_share": 0.30, "top3_market_share": 0.65},
                "horses": [
                    {
                        "post_no": 1,
                        "horse_no": 1,
                        "name": horse_name,
                        "sex_age": "牡4",
                        "impost": 58.0,
                        "jockey": "テスト騎手",
                        "weight_raw": "500(0)",
                        "win_odds": 3.0,
                        "popularity": 1,
                        "stats": {"running_style": "先行・好位", "venue_record": "[1-0-0-0]", "distance_record": "[1-0-0-0]", "venue_distance_record": "[1-0-0-0]", "turn_record": "[1-0-0-0]", "going_records": {"道悪計": "[0-0-0-0]"}, "avg_margin_last5": 0.0, "avg_last3f_last5": 36.5, "avg_pci_last5": 48.0, "rotation_label": "中3週"},
                        "win5_metrics": {"market_win_share": 0.30, "total_win_rate": 0.50, "place_minus_win_gap": 0.20},
                    }
                ],
            }

        data = {
            "win5_meta": {"target_date": "2026-12-13", "carryover_yen": 0, "source_url": "https://race.netkeiba.com/top/win5.html"},
            "legs": [_mk_leg(k, f"20260605030{k}", f"レース{k}", f"専用ホース{k}") for k in range(1, 6)],
        }
        with tempfile.TemporaryDirectory() as tmp:
            paths = fwb.write_split_bundle(data, Path(tmp))
            self.assertTrue(Path(paths["overview"]).is_file())
            self.assertTrue(Path(paths["bundle_json"]).is_file())
            leg2_txt = Path(paths["leg_2"]).read_text(encoding="utf-8")
            self.assertIn("専用ホース2", leg2_txt)
            self.assertNotIn("専用ホース1", leg2_txt)


if __name__ == "__main__":
    unittest.main()
