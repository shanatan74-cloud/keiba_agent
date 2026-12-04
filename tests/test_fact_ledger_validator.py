"""Unit tests for fact_ledger_validator.py."""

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
    / "fact_ledger_validator.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("fact_ledger_validator", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["fact_ledger_validator"] = module
    spec.loader.exec_module(module)
    return module


validator = _load_module()


def _valid_sample() -> dict:
    return {
        "target_year": 2026,
        "race": {
            "name": {
                "value": "第27回 チャンピオンズカップ",
                "status": "verified",
                "source_tier": "primary",
                "source_url": "https://www.jra.go.jp/race/2026/chukyo11.html",
                "evidence_quote": "2026年12月6日 第27回チャンピオンズカップ",
            },
            "date": {
                "value": "2026-12-06",
                "status": "verified",
                "source_tier": "primary",
                "source_url": "https://www.jra.go.jp/race/2026/chukyo11.html",
                "evidence_quote": "2026年12月6日（日曜）中京11R",
            },
            "venue": {
                "value": "中京",
                "status": "verified",
                "source_tier": "primary",
                "source_url": "https://www.jra.go.jp/race/2026/chukyo11.html",
                "evidence_quote": "第4回中京競馬第2日",
            },
            "distance": {
                "value": "ダート1800m",
                "status": "verified",
                "source_tier": "primary",
                "source_url": "https://www.jra.go.jp/race/2026/chukyo11.html",
                "evidence_quote": "1800メートル（ダート・左）",
            },
        },
        "weather_track": [
            {
                "field": "12/6予報",
                "value": "曇りのち雨",
                "status": "verified",
                "source_tier": "primary",
                "source_url": "https://www.jma.go.jp/bosai/forecast/data/forecast/230000.json",
                "evidence_quote": "くもり のち 雨",
            }
        ],
        "horses": [
            {
                "horse_no": 11,
                "post_no": 6,
                "name": "ミッキーファイト",
                "facts": {
                    "jockey": {
                        "value": "C.ルメール",
                        "status": "corrected",
                        "source_tier": "primary",
                        "source_url": "https://www.jra.go.jp/race/2026/chukyo11.html",
                        "evidence_quote": "11 ミッキーファイト 58.0 騎手確定",
                    },
                    "venue_record": {
                        "value": "初コース",
                        "status": "verified",
                        "source_tier": "secondary",
                        "source_url": "https://db.netkeiba.com/horse/2021105898/",
                        "evidence_quote": "中京競馬場出走歴なし",
                    },
                    "workout_weight": {
                        "value": "未確認",
                        "status": "unverified",
                        "source_tier": "unverified",
                        "source_url": "",
                        "evidence_quote": "",
                    },
                },
            }
        ],
    }


class FactLedgerValidatorTestCase(unittest.TestCase):
    def test_valid_ledger_passes(self) -> None:
        res = validator.validate_fact_ledger(_valid_sample(), sanitize=True)
        self.assertTrue(res["valid"])
        self.assertEqual(res["verified_count"], 6)
        self.assertEqual(res["corrected_count"], 1)
        self.assertEqual(res["unverified_count"], 1)
        self.assertEqual(res["rejected_count"], 0)
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["audit_downgrades"], [])

    def test_missing_url_and_evidence_rejected_and_sanitized(self) -> None:
        ledger = _valid_sample()
        ledger["horses"][0]["facts"]["jockey"] = {
            "value": "戸崎圭太",
            "status": "verified",
            "source_tier": "primary",
            "source_url": "",
            "evidence_quote": "",
        }
        res = validator.validate_fact_ledger(ledger, sanitize=True)
        self.assertFalse(res["valid"])
        self.assertEqual(res["rejected_count"], 1)
        self.assertEqual(len(res["audit_downgrades"]), 1)
        sanitized_jockey = res["sanitized_ledger"]["horses"][0]["facts"]["jockey"]
        self.assertEqual(sanitized_jockey["value"], "未確認")
        self.assertEqual(sanitized_jockey["status"], "rejected")

    def test_hedging_words_detected_and_sanitized(self) -> None:
        for vague in ("[2-0-1-0]程度", "[3-0-0-1]付近", "おそらく逃げ", "約11.0倍", "不明？"):
            ledger = _valid_sample()
            ledger["horses"][0]["facts"]["venue_record"] = {
                "value": vague,
                "status": "verified",
                "source_tier": "secondary",
                "source_url": "https://db.netkeiba.com/horse/2021105898/",
                "evidence_quote": "過去成績参照",
            }
            res = validator.validate_fact_ledger(ledger, sanitize=True)
            self.assertFalse(res["valid"], f"Expected failure for {vague}")
            self.assertTrue(
                any("hedging_detected" in e for e in res["errors"]),
                f"Expected hedging_detected for {vague}: {res['errors']}",
            )
            self.assertEqual(
                res["sanitized_ledger"]["horses"][0]["facts"]["venue_record"]["value"],
                "未確認",
            )

    def test_year_mismatch_and_duplicates_detected(self) -> None:
        ledger = _valid_sample()
        ledger["race"]["date"]["value"] = "2024-12-01"
        ledger["horses"].append(
            {
                "horse_no": 11,
                "post_no": 6,
                "name": "ミッキー ファイト",
                "facts": {},
            }
        )
        res = validator.validate_fact_ledger(ledger, sanitize=False)
        self.assertFalse(res["valid"])
        self.assertTrue(any("year_mismatch" in e for e in res["errors"]))
        self.assertTrue(any("duplicate_horse_no" in e for e in res["errors"]))
        self.assertTrue(any("duplicate_horse_name" in e for e in res["errors"]))

    def test_strict_cli_and_markdown_output(self) -> None:
        dirty = _valid_sample()
        dirty["horses"][0]["facts"]["venue_record"]["value"] = "[2-0-1-0]程度"

        proc_strict = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--stdin", "--format", "json", "--sanitize", "--strict"],
            input=json.dumps(dirty, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc_strict.returncode, 1)
        out_json = json.loads(proc_strict.stdout)
        self.assertFalse(out_json["valid"])
        self.assertEqual(out_json["rejected_count"], 1)

        proc_md = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--stdin", "--format", "markdown", "--sanitize"],
            input=json.dumps(dirty, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc_md.returncode, 0)
        self.assertIn("自動降格ログ", proc_md.stdout)
        self.assertIn("`未確認`", proc_md.stdout)


if __name__ == "__main__":
    unittest.main()
