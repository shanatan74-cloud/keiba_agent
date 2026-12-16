"""Offline unit tests for fetch_race_bundle.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path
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
    / "fetch_race_bundle.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("fetch_race_bundle", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["fetch_race_bundle"] = module
    spec.loader.exec_module(module)
    return module


frb = _load_module()


MOCK_SHUTUBA_HTML = """
<html><body>
<div class="RaceName">チャンピオンズC</div>
<div class="RaceData01">15:40発走 /<span> ダ1800m</span> 左 / 馬場: 重</div>
<div class="RaceData02"><span>4回</span><span>中京</span><span>2日目</span><span>オープン</span></div>
<table>
<tr class="HorseList" id="tr_11">
  <td class="Waku6 Txt_C"><span>6</span></td>
  <td class="Umaban6 Txt_C">11</td>
  <td class="HorseInfo"><span class="HorseName"><a href="https://db.netkeiba.com/horse/2021105615">ミッキーファイト</a></span></td>
  <td class="Barei Txt_C">牡5</td>
  <td class="Txt_C">58.0</td>
  <td class="Jockey"><a href="https://db.netkeiba.com/jockey/05386/"> 戸崎圭</a></td>
  <td class="Trainer"><span class="Label1">美浦</span><a href="#">田中博</a></td>
  <td class="Weight">556<small>(+4)</small></td>
</tr>
<tr class="HorseList" id="sticky_dup_11">
  <td class="Num Waku6 Sticky"><div>6</div></td>
  <td class="Horse_Info Horse_Link"><a href="https://db.netkeiba.com/horse/2021105615">ミッキーファイト</a></td>
</tr>
<tr class="HorseList" id="tr_4">
  <td class="Waku2 Txt_C"><span>2</span></td>
  <td class="Umaban2 Txt_C">4</td>
  <td class="HorseInfo"><span class="HorseName"><a href="https://db.netkeiba.com/horse/2023100001">パイロマンサー</a></span></td>
  <td class="Barei Txt_C">牡3</td>
  <td class="Txt_C">57.0</td>
  <td class="Jockey"><a href="#">ルメール</a></td>
  <td class="Trainer"><a href="#">吉村</a></td>
  <td class="Weight">522(+1)</td>
</tr>
</table>
</body></html>
"""

MOCK_CAREER_HTML = """
<html><body>
<table class="db_h_race_results">
<thead><tr>
  <th>日付</th><th>開催</th><th>天気</th><th>R</th><th>レース名</th><th>映像</th>
  <th>頭数</th><th>枠番</th><th>馬番</th><th>オッズ</th><th>人気</th><th>着順</th>
  <th>騎手</th><th>斤量</th><th>距離</th><th>水分量</th><th>馬場</th><th>馬場指数</th>
  <th>タイム</th><th>着差</th><th>T指数</th><th>TM</th><th>S</th><th>T</th><th>L</th>
  <th>通過</th><th>ペース</th><th>上り</th><th>馬体重</th><th>厩舎</th><th>備考</th><th>勝馬</th><th>賞金</th>
</tr></thead>
<tbody>
<tr>
  <td>2026/11/08</td><td>3京都2</td><td>曇</td><td>11</td><td>みやこS(GIII)</td><td></td>
  <td>16</td><td>4</td><td>7</td><td>5.2</td><td>2</td><td>4</td>
  <td>戸崎</td><td>58</td><td>ダ1800</td><td></td><td>稍</td><td>-5</td>
  <td>1:51.0</td><td>0.5</td><td>90</td><td></td><td></td><td></td><td></td>
  <td>10-10-9-9</td><td>36.0-37.5</td><td>36.3</td><td>552(+2)</td><td></td><td></td><td>(勝馬)</td><td>300</td>
</tr>
<tr>
  <td>2026/09/30</td><td>船橋</td><td>雨</td><td>11</td><td>日本テレビ盃</td><td></td>
  <td>10</td><td>7</td><td>7</td><td>1.2</td><td>1</td><td>1</td>
  <td>戸崎</td><td>58</td><td>ダ1800</td><td></td><td>不</td><td>-22</td>
  <td>1:52.1</td><td>-0.6</td><td>96</td><td></td><td></td><td></td><td></td>
  <td>3-3-3-1</td><td>37.1-37.2</td><td>36.8</td><td>550(0)</td><td></td><td></td><td>(2着馬)</td><td>4000</td>
</tr>
<tr>
  <td>2026/06/01</td><td>2中京1</td><td>晴</td><td>11</td><td>平安参考</td><td></td>
  <td>16</td><td>2</td><td>3</td><td>3.1</td><td>2</td><td>2</td>
  <td>戸崎</td><td>57</td><td>ダ1800</td><td></td><td>良</td><td>0</td>
  <td>1:50.5</td><td>0.2</td><td>92</td><td></td><td></td><td></td><td></td>
  <td>4-4-4-2</td><td>36.5-36.5</td><td>36.5</td><td>550(0)</td><td></td><td></td><td>(勝馬)</td><td>1200</td>
</tr>
</tbody>
</table>
</body></html>
"""

MOCK_EARLIER_RESULT_HTML = """
<html><body>
<div class="RaceName">テスト1R</div>
<div class="RaceData01">10:00発走 /<span> ダ1800m</span> 左 / 重</div>
<table class="RaceTable01">
<thead><tr><th>着順</th><th>枠</th><th>馬番</th><th>馬名</th><th>性齢</th><th>斤量</th><th>騎手</th><th>タイム</th><th>着差</th><th>人気</th><th>オッズ</th><th>後3F</th><th>通過</th><th>厩舎</th><th>馬体重</th></tr></thead>
<tbody>
<tr><td>1</td><td>6</td><td>11</td><td>ホースA</td><td>牡4</td><td>58</td><td>騎手A</td><td>1:51.0</td><td></td><td>1</td><td>2.0</td><td>36.2</td><td>3-3-3-2</td><td>美浦</td><td>500(0)</td></tr>
<tr><td>2</td><td>2</td><td>4</td><td>ホースB</td><td>牡4</td><td>58</td><td>騎手B</td><td>1:51.2</td><td>0.2</td><td>3</td><td>8.0</td><td>36.4</td><td>5-5-4-4</td><td>栗東</td><td>490(+2)</td></tr>
<tr><td>3</td><td>7</td><td>13</td><td>ホースC</td><td>牝4</td><td>56</td><td>騎手C</td><td>1:51.5</td><td>0.3</td><td>2</td><td>5.0</td><td>36.9</td><td>1-1-1-1</td><td>栗東</td><td>470(-4)</td></tr>
</tbody>
</table>
</body></html>
"""


class FetchRaceBundleTestCase(unittest.TestCase):
    def test_parse_shutuba_html_deduplicates_and_extracts_entries(self) -> None:
        parsed = frb.parse_shutuba_html(MOCK_SHUTUBA_HTML, "202607040211")
        self.assertEqual(parsed["race_name"], "チャンピオンズC")
        self.assertEqual(parsed["venue"], "中京")
        self.assertEqual(parsed["surface"], "ダート")
        self.assertEqual(parsed["distance"], 1800)
        self.assertEqual(parsed["turn"], "左")
        self.assertEqual(parsed["going"], "重")
        self.assertEqual(parsed["field_size"], 2)
        nos = [e["horse_no"] for e in parsed["entries"]]
        self.assertEqual(nos, [4, 11])
        mickey = parsed["entries"][1]
        self.assertEqual(mickey["name"], "ミッキーファイト")
        self.assertEqual(mickey["impost"], 58.0)
        self.assertEqual(mickey["body_weight"], 556)
        self.assertEqual(mickey["weight_diff"], 4)

    def test_career_stats_aggregation_and_hidden_form(self) -> None:
        runs = frb.parse_horse_career_html(MOCK_CAREER_HTML)
        self.assertEqual(len(runs), 3)
        stats = frb.aggregate_horse_stats(
            runs,
            target_surface="ダート",
            target_distance=1800,
            target_venue="中京",
            target_turn="左",
            race_date="2026-12-06",
            current_impost=58.0,
        )
        self.assertEqual(stats["total_record"], "[1-1-0-1]")
        self.assertEqual(stats["venue_record"], "[0-1-0-0]")
        self.assertEqual(stats["distance_record"], "[1-1-0-1]")
        self.assertEqual(stats["venue_distance_record"], "[0-1-0-0]")
        self.assertEqual(stats["turn_record"], "[1-1-0-0]")
        self.assertEqual(stats["going_records"]["道悪計"], "[1-0-0-1]")
        self.assertEqual(stats["impost_diff"], 0.0)
        self.assertEqual(stats["days_since_last_race"], 28)
        self.assertIsNotNone(stats["avg_pci_last5"])
        self.assertTrue(len(stats["hidden_form_flags"]) >= 1)
        self.assertIn("4着も着差+0.5秒差", stats["hidden_form_flags"][0])

    def test_same_day_bias_calculation(self) -> None:
        r1 = frb.parse_result_summary_html(MOCK_EARLIER_RESULT_HTML, "202607040201")
        bias = frb.compute_same_day_bias([r1], "ダート")
        self.assertEqual(bias["sample_races"], 1)
        self.assertEqual(bias["top3_inner_post_count"], 1)
        self.assertEqual(bias["top3_outer_post_count"], 2)
        self.assertEqual(bias["avg_winner_c4_pos"], 2.0)
        self.assertEqual(bias["top2_c4_within4_rate"], 1.0)

    def test_lookup_ticket_odds_all_bet_types_and_comma_parsing(self) -> None:
        mock_payloads = {
            1: {
                "status": "result",
                "data": {
                    "official_datetime": "2026-12-06 15:50:05",
                    "odds": {"1": {"11": ["1.9", "0.0", "1"]}, "2": {"11": ["1.2", "1.4", "1"]}},
                },
            },
            4: {
                "status": "result",
                "data": {
                    "official_datetime": "2026-12-06 15:50:05",
                    "odds": {"4": {"1112": ["7.5", "0.0", "3"]}},
                },
            },
            7: {
                "status": "result",
                "data": {
                    "official_datetime": "2026-12-06 15:50:05",
                    "odds": {"7": {"041112": ["48.2", "0.0", "12"]}},
                },
            },
            8: {
                "status": "result",
                "data": {
                    "official_datetime": "2026-12-06 15:50:05",
                    "odds": {"8": {"111204": ["1,399.2", "0.0", "99"]}},
                },
            },
        }
        win = frb.lookup_ticket_odds(mock_payloads, "単勝", "11")
        self.assertTrue(win["found"])
        self.assertEqual(win["odds"], 1.9)

        quinella = frb.lookup_ticket_odds(mock_payloads, "馬連", "12-11")
        self.assertTrue(quinella["found"])
        self.assertEqual(quinella["combo_key"], "1112")
        self.assertEqual(quinella["odds"], 7.5)

        trio = frb.lookup_ticket_odds(mock_payloads, "3連複", "12-4-11")
        self.assertTrue(trio["found"])
        self.assertEqual(trio["combo_key"], "041112")
        self.assertEqual(trio["odds"], 48.2)

        trifecta = frb.lookup_ticket_odds(mock_payloads, "3連単", "11->12->4")
        self.assertTrue(trifecta["found"])
        self.assertEqual(trifecta["combo_key"], "111204")
        self.assertEqual(trifecta["odds"], 1399.2)

    def test_expert_metrics_transport_slope_fresh_jockey_weight_and_markdown(self) -> None:
        self.assertEqual(frb._classify_transport("美浦・田中博", "中京"), "長距離遠征(関西・西日本)")
        self.assertEqual(frb._classify_transport("美浦・田中博", "東京"), "地元(関東)")
        self.assertEqual(frb._classify_transport("栗東・吉村", "阪神"), "地元(関西)")
        self.assertEqual(frb._classify_transport("栗東・吉村", "中山"), "長距離遠征(関東・東日本)")

        runs = frb.parse_horse_career_html(MOCK_CAREER_HTML)
        self.assertEqual(runs[0]["c1_pos"], 10)
        self.assertEqual(runs[0]["body_weight_kg"], 552)

        stats = frb.aggregate_horse_stats(
            runs,
            target_surface="ダート",
            target_distance=1800,
            target_venue="中京",
            target_turn="左",
            race_date="2026-12-06",
            current_impost=58.0,
            current_jockey="戸崎圭",
            current_body_weight=556,
        )
        self.assertEqual(stats["target_slope_type"], "急坂")
        self.assertEqual(stats["slope_record"], "[0-1-0-0]")
        # 2026/09/30 vs 2026/06/01 = 121 days >= 90 -> 1st place on layoff
        self.assertEqual(stats["fresh_record"], "[1-0-0-0]")
        self.assertEqual(stats["distance_change"], 0)
        self.assertEqual(stats["distance_change_label"], "同距離")
        self.assertEqual(stats["surface_change"], "継続")
        self.assertFalse(stats["jockey_changed"])
        self.assertEqual(stats["jockey_combo_record"], "[1-1-0-1]")
        self.assertEqual(stats["good_weight_range"], "550kg")
        self.assertEqual(stats["weight_vs_good_range"], "レンジ上限+6kg")
        self.assertEqual(stats["front_lead_count_last5"], 0)
        self.assertIsNotNone(stats["avg_corner1_ratio_last5"])
        self.assertIsNotNone(stats["avg_position_gain_last5"])
        self.assertEqual(stats["last3_runs"][0]["jockey"], "戸崎")
        self.assertEqual(stats["last3_runs"][0]["field_size"], 16)

        r1 = frb.parse_result_summary_html(MOCK_EARLIER_RESULT_HTML, "202607040201")
        bias = frb.compute_same_day_bias([r1], "ダート")
        self.assertEqual(bias["winner_c4_1st_count"], 0)
        self.assertEqual(bias["top3_closer_count"], 0)
        self.assertEqual(bias["avg_winner_last3f"], 36.2)

        mock_bundle = {
            "race": {
                "race_id": "202607040211",
                "race_name": "チャンピオンズC",
                "venue": "中京",
                "surface": "ダート",
                "distance": 1800,
                "turn": "左",
                "going": "重",
                "post_time": "15:40",
                "field_size": 1,
                "race_data02": "4回中京2日目",
                "source_url": "https://race.netkeiba.com/race/shutuba.html?race_id=202607040211",
            },
            "same_day_bias": bias,
            "horses": [
                {
                    "post_no": 6,
                    "horse_no": 11,
                    "name": "ミッキーファイト",
                    "sex_age": "牡5",
                    "impost": 58.0,
                    "jockey": "戸崎圭",
                    "weight_raw": "556(+4)",
                    "transport": "長距離遠征(関西・西日本)",
                    "stats": stats,
                }
            ],
        }
        md = frb.format_bundle_markdown(mock_bundle)
        self.assertIn("条件変化・展開先行力・騎手コンビ・ローテ・馬体重詳細", md)
        self.assertIn("出走馬 近3走詳細", md)
        self.assertIn("長距離遠征(関西・西日本)", md)
        self.assertIn("みやこS(GIII)", md)


if __name__ == "__main__":
    unittest.main()
