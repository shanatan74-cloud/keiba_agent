#!/usr/bin/env python3
"""Read-only fetcher for official JMA weather JSON and allowlisted racing primary pages."""

from __future__ import annotations

import argparse
from html.parser import HTMLParser
import json
import re
import sys
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

ALLOWED_HOSTS = frozenset(
    {
        "www.jra.go.jp",
        "jra.go.jp",
        "www.keiba.go.jp",
        "keiba.go.jp",
        "race.netkeiba.com",
        "db.netkeiba.com",
        "news.netkeiba.com",
        "www.jma.go.jp",
        "tenki.jp",
        "weathernews.jp",
    }
)

JMA_VENUE_CODES: dict[str, tuple[str, str]] = {
    "札幌": ("016000", "石狩・空知・後志地方（札幌）"),
    "函館": ("017000", "渡島・檜山地方（函館）"),
    "福島": ("070000", "福島県（福島）"),
    "新潟": ("150000", "新潟県（新潟）"),
    "東京": ("130000", "東京都（府中・東京）"),
    "中山": ("120000", "千葉県（船橋・中山）"),
    "中京": ("230000", "愛知県（豊明・中京）"),
    "京都": ("260000", "京都府（伏見・京都）"),
    "阪神": ("280000", "兵庫県（宝塚・阪神）"),
    "小倉": ("400000", "福岡県（北九州・小倉）"),
    "大井": ("130000", "東京都（品川・大井）"),
    "川崎": ("140000", "神奈川県（川崎）"),
    "船橋": ("120000", "千葉県（船橋）"),
    "浦和": ("110000", "埼玉県（さいたま・浦和）"),
    "園田": ("280000", "兵庫県（尼崎・園田）"),
    "門別": ("016000", "北海道（日高・門別参考）"),
    "盛岡": ("030000", "岩手県（盛岡）"),
    "名古屋": ("230000", "愛知県（弥富・名古屋）"),
    "笠松": ("210000", "岐阜県（笠松）"),
    "金沢": ("170000", "石川県（金沢）"),
    "高知": ("390000", "高知県（高知）"),
    "佐賀": ("410000", "佐賀県（鳥栖・佐賀）"),
}


def _configure_utf8() -> None:
    """Ensure stdout and stderr emit UTF-8 on Windows consoles."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except OSError:
                pass


def validate_allowlisted_url(url: str) -> str:
    """Validate that url uses HTTPS and targets an allowlisted hostname."""
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https":
        raise ValueError(f"https:// スキームのみ許可されています: {url}")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        raise ValueError(
            f"許可されていないドメイン '{host}' です。許可ドメイン: {', '.join(sorted(ALLOWED_HOSTS))}"
        )
    return url.strip()


def resolve_jma_venue(venue: str) -> tuple[str, str, str]:
    """Return (office_code, area_label, official_jma_url) for a racecourse name."""
    cleaned = venue.strip().replace("競馬場", "")
    if cleaned not in JMA_VENUE_CODES:
        supported = "、".join(JMA_VENUE_CODES.keys())
        raise ValueError(
            f"未対応の競馬場名 '{venue}' です。対応競馬場: {supported}"
        )
    code, label = JMA_VENUE_CODES[cleaned]
    return code, label, f"https://www.jma.go.jp/bosai/forecast/data/forecast/{code}.json"


def _http_get_bytes(url: str, timeout: int = 12) -> tuple[int, str, bytes]:
    validate_allowlisted_url(url)
    req = Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "ja,en;q=0.5",
        },
    )
    with urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        content_type = resp.headers.get("Content-Type", "") or ""
        raw = resp.read()
        return status, content_type, raw


def _detect_encoding(raw: bytes, content_type: str) -> str:
    m_ct = re.search(r"charset=([A-Za-z0-9_\-]+)", content_type, re.IGNORECASE)
    candidates: list[str] = []
    if m_ct:
        candidates.append(m_ct.group(1))
    head = raw[:4096].decode("ascii", errors="ignore")
    m_meta = re.search(
        r'<meta[^>]+charset=["\']?\s*([A-Za-z0-9_\-]+)', head, re.IGNORECASE
    )
    if m_meta:
        candidates.append(m_meta.group(1))
    candidates.extend(["utf-8", "cp932", "euc_jp"])

    normalized: list[str] = []
    for enc in candidates:
        low = enc.lower().replace("-", "_")
        if low in ("shift_jis", "sjis", "x_sjis"):
            low = "cp932"
        if low not in normalized:
            normalized.append(low)

    for enc in normalized:
        try:
            raw.decode(enc)
            return enc
        except (LookupError, UnicodeDecodeError):
            continue
    return "utf-8"


class _StructuredHTMLParser(HTMLParser):
    """Extract title, readable text lines, and pipe-delimited table rows."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._current_cell: list[str] = []
        self._current_row: list[str] = []
        self._current_line: list[str] = []
        self.lines: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg"):
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = True
        elif t == "table":
            self._flush_line()
            self._in_table = True
        elif t == "tr":
            self._flush_line()
            self._in_row = True
            self._current_row = []
        elif t in ("th", "td"):
            self._in_cell = True
            self._current_cell = []
        elif t in ("p", "div", "li", "h1", "h2", "h3", "h4", "br", "dt", "dd"):
            if not self._in_cell:
                self._flush_line()

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg"):
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = False
        elif t in ("th", "td"):
            if self._in_cell:
                cell_text = " ".join("".join(self._current_cell).split())
                self._current_row.append(cell_text)
                self._current_cell = []
                self._in_cell = False
        elif t == "tr":
            if self._in_row:
                if any(c for c in self._current_row):
                    self.lines.append("| " + " | ".join(self._current_row) + " |")
                self._current_row = []
                self._in_row = False
        elif t == "table":
            self._in_table = False
            self._flush_line()
        elif t in ("p", "div", "li", "h1", "h2", "h3", "h4", "dt", "dd"):
            if not self._in_cell:
                self._flush_line()

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self._title_parts.append(data)
        if self._in_cell:
            self._current_cell.append(data)
        else:
            self._current_line.append(data)

    def _flush_line(self) -> None:
        text = " ".join("".join(self._current_line).split())
        self._current_line = []
        if text:
            self.lines.append(text)

    def finalize(self) -> tuple[str, str]:
        self._flush_line()
        title = " ".join("".join(self._title_parts).split())
        deduped: list[str] = []
        for line in self.lines:
            if not deduped or deduped[-1] != line:
                deduped.append(line)
        return title, "\n".join(deduped)


def parse_html_to_text(
    raw: bytes,
    url: str,
    status: int = 200,
    content_type: str = "",
    max_chars: int = 12000,
) -> dict[str, Any]:
    """Decode HTML bytes cleanly and extract structured readable text."""
    encoding = _detect_encoding(raw, content_type)
    decoded = raw.decode(encoding, errors="replace")

    if "application/json" in content_type.lower() or url.lower().endswith(".json"):
        text = decoded[:max_chars]
        return {
            "url": url,
            "status": status,
            "encoding": encoding,
            "title": "",
            "truncated": len(decoded) > max_chars,
            "text": text,
        }

    parser = _StructuredHTMLParser()
    parser.feed(decoded)
    parser.close()
    title, text = parser.finalize()
    truncated = len(text) > max_chars
    if truncated:
        text = text[:max_chars] + "\n... [truncated]"
    return {
        "url": url,
        "status": status,
        "encoding": encoding,
        "title": title,
        "truncated": truncated,
        "text": text,
    }


def parse_jma_forecast_json(
    data: list[dict[str, Any]],
    venue: str,
    code: str,
    area_label: str,
    url: str,
) -> dict[str, Any]:
    """Extract concise official weather, precipitation probabilities, and temps from JMA JSON."""
    if not isinstance(data, list) or not data:
        raise ValueError("気象庁JSONの形式が不正です。")

    short_term = data[0] if len(data) > 0 else {}
    weekly = data[1] if len(data) > 1 else {}

    publishing_office = short_term.get("publishingOffice", "")
    report_datetime = short_term.get("reportDatetime", "")

    area_weathers: list[dict[str, Any]] = []
    pop_series: list[dict[str, Any]] = []
    temp_series: list[dict[str, Any]] = []

    for ts in short_term.get("timeSeries", []):
        time_defines = ts.get("timeDefines", [])
        areas = ts.get("areas", [])
        if not areas:
            continue
        first_area = areas[0]
        if "weathers" in first_area:
            for a in areas:
                area_weathers.append(
                    {
                        "area": a.get("area", {}).get("name", ""),
                        "timeDefines": time_defines,
                        "weathers": a.get("weathers", []),
                        "winds": a.get("winds", []),
                        "waves": a.get("waves", []),
                    }
                )
        elif "pops" in first_area:
            for a in areas:
                pop_series.append(
                    {
                        "area": a.get("area", {}).get("name", ""),
                        "timeDefines": time_defines,
                        "pops": a.get("pops", []),
                    }
                )
        elif "temps" in first_area:
            for a in areas:
                temp_series.append(
                    {
                        "area": a.get("area", {}).get("name", ""),
                        "timeDefines": time_defines,
                        "temps": a.get("temps", []),
                    }
                )

    weekly_summary: list[dict[str, Any]] = []
    for ts in weekly.get("timeSeries", []):
        time_defines = ts.get("timeDefines", [])
        areas = ts.get("areas", [])
        if not areas:
            continue
        first_area = areas[0]
        if "weatherCodes" in first_area:
            weekly_summary.append(
                {
                    "area": first_area.get("area", {}).get("name", ""),
                    "timeDefines": time_defines,
                    "weatherCodes": first_area.get("weatherCodes", []),
                    "pops": first_area.get("pops", []),
                    "reliabilities": first_area.get("reliabilities", []),
                }
            )

    return {
        "venue": venue,
        "jma_code": code,
        "area_label": area_label,
        "source_url": url,
        "publishing_office": publishing_office,
        "report_datetime": report_datetime,
        "area_weathers": area_weathers,
        "pop_series": pop_series,
        "temp_series": temp_series,
        "weekly_summary": weekly_summary,
    }


def format_jma_markdown(parsed: dict[str, Any]) -> str:
    """Format parsed JMA weather forecast into readable Japanese Markdown."""
    lines = [
        f"### 気象庁公式予報: {parsed['venue']}（{parsed['area_label']}）",
        f"- **発表機関**: {parsed['publishing_office']}（発表時刻: `{parsed['report_datetime']}`）",
        f"- **出典URL**: {parsed['source_url']}",
        "",
    ]

    if parsed["area_weathers"]:
        lines.append("#### 短期天気・風予報")
        for aw in parsed["area_weathers"][:2]:
            lines.append(f"- **地域: {aw['area']}**")
            for idx, dt in enumerate(aw["timeDefines"]):
                w = aw["weathers"][idx] if idx < len(aw["weathers"]) else "未確認"
                wind = aw["winds"][idx] if idx < len(aw["winds"]) else ""
                wind_str = f" / 風: {wind}" if wind else ""
                lines.append(f"  - `{dt}`: {w}{wind_str}")

    if parsed["pop_series"]:
        lines.append("")
        lines.append("#### 6時間ごとの降水確率（%）")
        pop_area = parsed["pop_series"][0]
        lines.append(f"- **対象地域**: {pop_area['area']}")
        pairs = [
            f"`{dt}`: {p}%"
            for dt, p in zip(pop_area["timeDefines"], pop_area["pops"])
        ]
        lines.append("  - " + " / ".join(pairs))

    if parsed["temp_series"]:
        lines.append("")
        lines.append("#### 予想気温（℃）")
        for t_area in parsed["temp_series"][:2]:
            pairs = [
                f"`{dt}`: {t}℃"
                for dt, t in zip(t_area["timeDefines"], t_area["temps"])
            ]
            lines.append(f"- **{t_area['area']}**: " + " / ".join(pairs))

    if parsed["weekly_summary"]:
        lines.append("")
        lines.append("#### 週間予報（参考: 降水確率・信頼度）")
        wk = parsed["weekly_summary"][0]
        lines.append(f"- **対象地域**: {wk['area']}")
        for idx, dt in enumerate(wk["timeDefines"]):
            pop = wk["pops"][idx] if idx < len(wk["pops"]) else "-"
            rel = wk["reliabilities"][idx] if idx < len(wk["reliabilities"]) else "-"
            code = wk["weatherCodes"][idx] if idx < len(wk["weatherCodes"]) else "-"
            lines.append(f"  - `{dt[:10]}`: 天気コード `{code}` / 降水確率 `{pop}%` / 信頼度 `{rel}`")

    return "\n".join(lines)


def fetch_jma_venue(venue: str) -> dict[str, Any]:
    code, label, url = resolve_jma_venue(venue)
    _, _, raw = _http_get_bytes(url)
    data = json.loads(raw.decode("utf-8"))
    return parse_jma_forecast_json(data, venue, code, label, url)


def fetch_allowlisted_url(url: str, max_chars: int = 12000) -> dict[str, Any]:
    status, content_type, raw = _http_get_bytes(url)
    return parse_html_to_text(
        raw, url=url, status=status, content_type=content_type, max_chars=max_chars
    )


def main(argv: list[str] | None = None) -> int:
    _configure_utf8()
    parser = argparse.ArgumentParser(
        description="JRA/気象庁/netkeiba等の許可済み公式・一次ソース取得ツール（読み取り専用）"
    )
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument(
        "--jma-venue",
        help="気象庁公式JSONを取得する競馬場名（例: 中京, 東京, 阪神, 中山）",
    )
    mode_group.add_argument(
        "--url",
        help="直接取得する許可ドメインの https:// URL",
    )
    parser.add_argument(
        "--max-chars",
        type=int,
        default=12000,
        help="URL本文抽出時の最大文字数 (デフォルト: 12000)",
    )
    parser.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="出力形式 (デフォルト: json)",
    )

    args = parser.parse_args(argv)
    try:
        if args.jma_venue:
            res = fetch_jma_venue(args.jma_venue)
            if args.format == "markdown":
                print(format_jma_markdown(res))
            else:
                print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            res = fetch_allowlisted_url(args.url, max_chars=args.max_chars)
            if args.format == "markdown":
                print(f"# {res['title'] or res['url']}\n- URL: {res['url']}\n- Encoding: {res['encoding']}\n\n{res['text']}")
            else:
                print(json.dumps(res, ensure_ascii=False, indent=2))
    except (ValueError, HTTPError, URLError, json.JSONDecodeError, OSError) as exc:
        err = {"error": str(exc)}
        if args.format == "markdown":
            print(f"[エラー] {exc}", file=sys.stderr)
        else:
            print(json.dumps(err, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
