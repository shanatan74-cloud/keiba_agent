"""Unit tests for render_ojisan_infographic.py."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / ".agents"
    / "plugins"
    / "hanuke-ojisan-predictor"
    / "skills"
    / "hanuke-ojisan-prediction"
    / "scripts"
    / "render_ojisan_infographic.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("render_ojisan_infographic", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["render_ojisan_infographic"] = module
    spec.loader.exec_module(module)
    return module


renderer = _load_module()


def _sample_payload() -> dict:
    return {
        "race_title": "第27回 チャンピオンズカップ（GⅠ）",
        "race_meta": "2026年12月6日 中京11R ダート1800m",
        "catchphrase": "抜けた前歯の数だけ万馬券が近づくんだっぺ！<テスト>",
        "wallet_budget": 3000,
        "snack_reserve": 500,
        "ojisan_mood": "もつ煮我慢して大穴一点突破",
        "confidence_meter": 98,
        "occult_reasons": [
            {"label": "抜けた歯サイン", "detail": "前歯3本抜けだから3枠と7枠が光って見えるっぺ"},
            {"label": "今朝のカップ麺サイン", "detail": "残り汁のネギが7の字だったから7番一択だ！"},
        ],
        "picks": [
            {"mark": "◎", "horse_no": "7", "horse_name": "ラムジェット", "odds": "22.0倍", "reason": "ロケットみてぇな名前で借金ごと宇宙へ飛んでくっぺ！"},
            {"mark": "○", "horse_no": "4", "horse_name": "パイロマンサー", "odds": "30.0倍", "reason": "火炎使いみてぇで寒空に縁起がいいっぺ"},
            {"mark": "▲", "horse_no": "16", "horse_name": "ムルソー", "odds": "40.0倍", "reason": "大外から一発かましそうだ"},
            {"mark": "☆", "horse_no": "1", "horse_name": "ヴァルツァーシャル", "odds": "60.0倍", "reason": "1枠1番は人生の原点だっぺ"},
            {"mark": "消", "horse_no": "11", "horse_name": "ミッキーファイト", "odds": "2.2倍", "reason": "1番人気はワシが買うと4着に沈む呪いがあるから消し！"},
        ],
        "tickets": [
            {"type": "単勝", "selection": "7", "stake": 1000, "dream_payout": "22,000円", "comment": "一発逆転の夢"},
            {"type": "ワイド", "selection": "4-7", "stake": 1000, "dream_payout": "15,000円", "comment": "今夜は寿司だっぺ"},
            {"type": "3連複", "selection": "4-7-16", "stake": 500, "dream_payout": "180,000円", "comment": "家賃3ヶ月分"},
        ],
        "failure_episode": "先週は本命がゲート出遅れで帰りの電車賃までスッて2駅歩いたっぺ…でも今日は違う！",
        "proverb": "「新聞の印を信じたら負け、赤ペンの勢いを信じろ！」",
        "disclaimer": "※本インフォグラフィックはお笑い・エンタメ専用（歯抜けおじさん予測）であり、的中や利益を保証するものではありません。",
    }


class OjisanInfographicTestCase(unittest.TestCase):
    def test_validate_and_html_rendering(self) -> None:
        payload = _sample_payload()
        summary = renderer.validate_and_summarize(payload)
        self.assertEqual(summary["wallet_budget"], 3000)
        self.assertEqual(summary["total_stake"], 2500)
        self.assertEqual(summary["remaining_wallet"], 500)
        self.assertTrue(summary["budget_ok"])

        html_out = renderer.build_infographic_html(payload, summary)
        self.assertIn("歯抜けおじさん予測", html_out)
        self.assertIn("&lt;テスト&gt;", html_out)
        self.assertIn("ラムジェット", html_out)
        self.assertIn("ミッキーファイト", html_out)
        self.assertIn("エンタメ専用", html_out)
        self.assertIn("<svg", html_out)

    def test_budget_overflow_and_non_100_rejected(self) -> None:
        bad_budget = _sample_payload()
        bad_budget["wallet_budget"] = 1000
        with self.assertRaises(ValueError):
            renderer.validate_and_summarize(bad_budget)

        bad_stake = _sample_payload()
        bad_stake["tickets"][0]["stake"] = 550
        with self.assertRaises(ValueError):
            renderer.validate_and_summarize(bad_stake)

    def test_end_to_end_pdf_generation(self) -> None:
        payload = _sample_payload()
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_out = Path(tmp_dir) / "test_ojisan.pdf"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--stdin",
                    "--output-pdf",
                    str(pdf_out),
                ],
                input=json.dumps(payload, ensure_ascii=False),
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            res = json.loads(proc.stdout)
            self.assertTrue(res["ok"])
            self.assertEqual(res["pages"], 1)
            self.assertTrue(pdf_out.is_file())
            self.assertGreater(pdf_out.stat().st_size, 10000)


if __name__ == "__main__":
    unittest.main()
