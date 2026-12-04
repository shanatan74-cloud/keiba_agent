"""Unit tests for fetch_verified_source.py (offline mocked parsing & allowlist tests)."""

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
    / "fetch_verified_source.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("fetch_verified_source", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["fetch_verified_source"] = module
    spec.loader.exec_module(module)
    return module


fetcher = _load_module()


class FetchVerifiedSourceTestCase(unittest.TestCase):
    def test_allowlist_and_https_enforcement(self) -> None:
        self.assertEqual(
            fetcher.validate_allowlisted_url("https://www.jra.go.jp/news/202612/120401.html"),
            "https://www.jra.go.jp/news/202612/120401.html",
        )
        self.assertEqual(
            fetcher.validate_allowlisted_url("https://db.netkeiba.com/horse/2021105898/"),
            "https://db.netkeiba.com/horse/2021105898/",
        )
        with self.assertRaises(ValueError):
            fetcher.validate_allowlisted_url("http://www.jra.go.jp/")
        with self.assertRaises(ValueError):
            fetcher.validate_allowlisted_url("https://example.com/fake-keiba")

    def test_jma_venue_mapping(self) -> None:
        code, label, url = fetcher.resolve_jma_venue("中京競馬場")
        self.assertEqual(code, "230000")
        self.assertIn("愛知", label)
        self.assertEqual(url, "https://www.jma.go.jp/bosai/forecast/data/forecast/230000.json")

        with self.assertRaises(ValueError):
            fetcher.resolve_jma_venue("架空競馬場")

    def test_parse_jma_forecast_json_and_markdown(self) -> None:
        sample_jma = [
            {
                "publishingOffice": "名古屋地方気象台",
                "reportDatetime": "2026-12-04T17:00:00+09:00",
                "timeSeries": [
                    {
                        "timeDefines": ["2026-12-05T00:00:00+09:00", "2026-12-06T00:00:00+09:00"],
                        "areas": [
                            {
                                "area": {"name": "西部"},
                                "weathers": ["晴れ時々曇り", "曇りのち雨"],
                                "winds": ["北西の風", "東の風"],
                                "waves": ["0.5m", "0.5m"],
                            }
                        ],
                    },
                    {
                        "timeDefines": ["2026-12-06T06:00:00+09:00", "2026-12-06T12:00:00+09:00"],
                        "areas": [{"area": {"name": "西部"}, "pops": ["70", "80"]}],
                    },
                    {
                        "timeDefines": ["2026-12-06T09:00:00+09:00"],
                        "areas": [{"area": {"name": "名古屋"}, "temps": ["17"]}],
                    },
                ],
            },
            {
                "timeSeries": [
                    {
                        "timeDefines": ["2026-12-06T00:00:00+09:00"],
                        "areas": [
                            {
                                "area": {"name": "愛知県"},
                                "weatherCodes": ["212"],
                                "pops": ["80"],
                                "reliabilities": ["A"],
                            }
                        ],
                    }
                ]
            },
        ]
        parsed = fetcher.parse_jma_forecast_json(
            sample_jma,
            venue="中京",
            code="230000",
            area_label="愛知県（豊明・中京）",
            url="https://www.jma.go.jp/bosai/forecast/data/forecast/230000.json",
        )
        self.assertEqual(parsed["publishing_office"], "名古屋地方気象台")
        self.assertEqual(parsed["pop_series"][0]["pops"], ["70", "80"])
        md = fetcher.format_jma_markdown(parsed)
        self.assertIn("名古屋地方気象台", md)
        self.assertIn("曇りのち雨", md)
        self.assertIn("80%", md)

    def test_parse_shift_jis_and_utf8_html_tables(self) -> None:
        html_str = """
        <html>
          <head><meta charset="Shift_JIS"><title>出馬表テスト</title></head>
          <body>
            <script>console.log("ignore me");</script>
            <h1>チャンピオンズカップ</h1>
            <table>
              <tr><th>枠</th><th>馬番</th><th>馬名</th></tr>
              <tr><td>6</td><td>11</td><td>ミッキーファイト</td></tr>
            </table>
          </body>
        </html>
        """
        raw_sjis = html_str.encode("cp932")
        res = fetcher.parse_html_to_text(
            raw_sjis,
            url="https://race.netkeiba.com/race/shutuba.html",
            content_type="text/html",
        )
        self.assertEqual(res["encoding"], "cp932")
        self.assertEqual(res["title"], "出馬表テスト")
        self.assertNotIn("ignore me", res["text"])
        self.assertIn("| 6 | 11 | ミッキーファイト |", res["text"])


if __name__ == "__main__":
    unittest.main()
