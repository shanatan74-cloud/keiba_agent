#!/usr/bin/env python3
"""Deterministic batch race fetcher, quantitative aggregator, and live JRA odds client."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from html.parser import HTMLParser
import importlib.util
import json
from pathlib import Path
import re
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError

_SCRIPT_DIR = Path(__file__).resolve().parent


def _load_fvs():
    spec = importlib.util.spec_from_file_location(
        "fetch_verified_source", _SCRIPT_DIR / "fetch_verified_source.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["fetch_verified_source"] = module
    spec.loader.exec_module(module)
    return module


try:
    import fetch_verified_source as fvs  # type: ignore[no-redef]
except ImportError:
    fvs = _load_fvs()


JRA_VENUE_MAP: dict[str, tuple[str, str]] = {
    "01": ("札幌", "右"),
    "02": ("函館", "右"),
    "03": ("福島", "右"),
    "04": ("新潟", "左"),
    "05": ("東京", "左"),
    "06": ("中山", "右"),
    "07": ("中京", "左"),
    "08": ("京都", "右"),
    "09": ("阪神", "右"),
    "10": ("小倉", "右"),
}

LEFT_TURN_VENUES = frozenset({"東京", "中京", "新潟", "浦和", "船橋", "川崎", "盛岡"})
RIGHT_TURN_VENUES = frozenset(
    {"札幌", "函館", "福島", "中山", "京都", "阪神", "小倉", "大井", "園田", "門別", "名古屋", "笠松", "金沢", "高知", "佐賀", "姫路", "水沢"}
)
STEEP_SLOPE_VENUES = frozenset({"中山", "阪神", "中京", "東京"})
FLAT_VENUES = frozenset({"京都", "新潟", "小倉", "福島", "札幌", "函館"})
_JOCKEY_MARK_RE = re.compile(r"[▲△☆★◇\s　]+")


def _classify_transport(trainer: str, venue: str) -> str:
    """Classify travel/transport burden from trainer stable affiliation and racecourse."""
    t = str(trainer or "")
    v = str(venue or "")
    if "海外" in t:
        return "海外遠征"
    if "地方" in t:
        return "地方遠征"
    if "美浦" in t:
        if v in ("東京", "中山"):
            return "地元(関東)"
        if v in ("新潟", "福島"):
            return "中距離輸送"
        if v in ("中京", "京都", "阪神", "小倉"):
            return "長距離遠征(関西・西日本)"
        if v in ("札幌", "函館"):
            return "北海道滞在/遠征"
    if "栗東" in t:
        if v in ("京都", "阪神", "中京"):
            return "地元(関西)"
        if v == "小倉":
            return "中距離輸送"
        if v in ("東京", "中山", "新潟", "福島"):
            return "長距離遠征(関東・東日本)"
        if v in ("札幌", "函館"):
            return "北海道滞在/遠征"
    return "未確認"


def _normalize_jockey_name(name: str) -> str:
    """Strip apprentice weight marks and whitespace for jockey matching."""
    cleaned = _JOCKEY_MARK_RE.sub("", str(name or "").strip())
    return "" if cleaned in ("", "未確認", "-") else cleaned


def _jockeys_match(a: str, b: str) -> bool | None:
    """Return True if two jockey names refer to the same rider, None if either is missing."""
    na = _normalize_jockey_name(a)
    nb = _normalize_jockey_name(b)
    if not na or not nb:
        return None
    if na == nb:
        return True
    if len(na) >= 2 and len(nb) >= 2 and (na.startswith(nb) or nb.startswith(na)):
        return True
    return False

ODDS_TYPE_MAP: dict[str, int] = {
    "単勝": 1,
    "複勝": 1,
    "馬連": 4,
    "ワイド": 5,
    "馬単": 6,
    "3連複": 7,
    "三連複": 7,
    "3連単": 8,
    "三連単": 8,
}

ODDS_KEY_IN_PAYLOAD: dict[str, str] = {
    "単勝": "1",
    "複勝": "2",
    "馬連": "4",
    "ワイド": "5",
    "馬単": "6",
    "3連複": "7",
    "三連複": "7",
    "3連単": "8",
    "三連単": "8",
}

UNORDERED_BET_TYPES = frozenset({"馬連", "ワイド", "3連複", "三連複", "枠連"})


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except OSError:
                pass


def infer_race_context_from_id(race_id: str) -> dict[str, Any]:
    """Infer year, venue, turn, and race number from a 12-digit netkeiba race_id."""
    cleaned = race_id.strip()
    if not re.fullmatch(r"\d{12}", cleaned):
        raise ValueError(f"race_id は12桁の数字で指定してください: {race_id}")
    year = int(cleaned[0:4])
    venue_code = cleaned[4:6]
    kai = int(cleaned[6:8])
    day = int(cleaned[8:10])
    race_no = int(cleaned[10:12])
    venue, turn = JRA_VENUE_MAP.get(venue_code, ("未確認", "未確認"))
    return {
        "race_id": cleaned,
        "year": year,
        "venue_code": venue_code,
        "venue": venue,
        "turn": turn,
        "kai": kai,
        "day": day,
        "race_no": race_no,
    }


def _strip_tags(html_fragment: str) -> str:
    no_script = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html_fragment, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", no_script)
    text = (
        text.replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
    )
    return " ".join(text.split())


def _safe_float(text: str) -> float | None:
    cleaned = text.replace(",", "").replace("倍", "").strip()
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _safe_int(text: str) -> int | None:
    m = re.search(r"-?\d+", text.replace(",", ""))
    if not m:
        return None
    try:
        return int(m.group(0))
    except ValueError:
        return None


class _SimpleTableParser(HTMLParser):
    """Extract tables as lists of rows of raw inner text + class attributes."""

    def __init__(self, target_table_class: str) -> None:
        super().__init__(convert_charrefs=True)
        self.target_class = target_table_class
        self._table_depth = 0
        self._in_target = False
        self._in_row = False
        self._in_cell = False
        self._current_cell_parts: list[str] = []
        self._current_row: list[dict[str, str]] = []
        self._current_cell_tag = ""
        self._current_cell_cls = ""
        self.rows: list[list[dict[str, str]]] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = dict(attrs)
        if t in ("script", "style"):
            self._skip += 1
            return
        if self._skip > 0:
            return
        cls = attr_map.get("class") or ""
        if t == "table":
            if self._in_target:
                self._table_depth += 1
            elif self.target_class in cls:
                self._in_target = True
                self._table_depth = 1
        elif self._in_target and self._table_depth == 1:
            if t == "tr":
                self._in_row = True
                self._current_row = []
            elif t in ("th", "td") and self._in_row:
                self._in_cell = True
                self._current_cell_tag = t
                self._current_cell_cls = cls
                self._current_cell_parts = []
            elif t == "br" and self._in_cell:
                self._current_cell_parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style"):
            if self._skip > 0:
                self._skip -= 1
            return
        if self._skip > 0:
            return
        if not self._in_target:
            return
        if t == "table":
            self._table_depth -= 1
            if self._table_depth <= 0:
                self._in_target = False
        elif self._table_depth == 1:
            if t in ("th", "td") and self._in_cell:
                text = " ".join("".join(self._current_cell_parts).split())
                self._current_row.append(
                    {
                        "tag": self._current_cell_tag,
                        "class": self._current_cell_cls,
                        "text": text,
                    }
                )
                self._in_cell = False
                self._current_cell_parts = []
            elif t == "tr" and self._in_row:
                if self._current_row:
                    self.rows.append(self._current_row)
                self._in_row = False
                self._current_row = []

    def handle_data(self, data: str) -> None:
        if self._skip == 0 and self._in_cell:
            self._current_cell_parts.append(data)


def parse_shutuba_html(html: str, race_id: str) -> dict[str, Any]:
    """Parse netkeiba shutuba HTML into structured race metadata and horse entry cards."""
    ctx = infer_race_context_from_id(race_id)

    m_name = re.search(r'class="[^"]*RaceName[^"]*"[^>]*>(.*?)</', html, re.S)
    race_name = _strip_tags(m_name.group(1)) if m_name else "未確認"

    m_d1 = re.search(r'class="[^"]*RaceData01[^"]*"[^>]*>(.*?)</div>', html, re.S)
    race_data01 = _strip_tags(m_d1.group(1)) if m_d1 else ""

    m_d2 = re.search(r'class="[^"]*RaceData02[^"]*"[^>]*>(.*?)</div>', html, re.S)
    race_data02 = _strip_tags(m_d2.group(1)) if m_d2 else ""

    # Parse surface, distance, turn, going, post_time from RaceData01
    surface = "未確認"
    distance: int | None = None
    m_dist = re.search(r"(芝|ダ|障)\s*(\d{3,4})\s*m?", race_data01)
    if m_dist:
        s_char = m_dist.group(1)
        surface = {"芝": "芝", "ダ": "ダート", "障": "障害"}.get(s_char, "未確認")
        distance = int(m_dist.group(2))

    turn = ctx["turn"]
    if "左" in race_data01:
        turn = "左"
    elif "右" in race_data01:
        turn = "右"
    elif "直線" in race_data01:
        turn = "直線"

    going = "未確認"
    m_going = re.search(r"馬場[:：]?\s*(良|稍重|稍|重|不良)|/(?:[^/]*?)(良|稍重|重|不良)(?:\s|$)", race_data01)
    if m_going:
        g_raw = m_going.group(1) or m_going.group(2)
        going = {"稍": "稍重", "不": "不良"}.get(g_raw, g_raw)

    m_time = re.search(r"(\d{1,2}:\d{2})発走", race_data01)
    post_time = m_time.group(1) if m_time else "未確認"

    venue = ctx["venue"]
    for cand in list(LEFT_TURN_VENUES | RIGHT_TURN_VENUES):
        if cand in race_data02:
            venue = cand
            break

    entries: list[dict[str, Any]] = []
    seen_horse_ids: set[str] = set()
    for row_match in re.finditer(r'<tr[^>]*class="[^"]*HorseList[^"]*"[^>]*>(.*?)</tr>', html, re.S):
        row_html = row_match.group(1)
        m_horse = re.search(
            r'href="https?://db\.netkeiba\.com/horse/(\d+)/?"[^>]*>(.*?)</a>',
            row_html,
            re.S,
        )
        if not m_horse:
            continue
        horse_id = m_horse.group(1)
        if horse_id in seen_horse_ids:
            continue
        horse_name = _strip_tags(m_horse.group(2))

        post_no = None
        m_waku = re.search(r'<td[^>]*class="[^"]*Waku\d+[^"]*"[^>]*>(.*?)</td>', row_html, re.S)
        if m_waku:
            post_no = _safe_int(_strip_tags(m_waku.group(1)))

        horse_no = None
        m_uma = re.search(r'<td[^>]*class="[^"]*Umaban\d+[^"]*"[^>]*>(.*?)</td>', row_html, re.S)
        if m_uma:
            horse_no = _safe_int(_strip_tags(m_uma.group(1)))

        sex_age = "未確認"
        m_barei = re.search(r'<td[^>]*class="[^"]*Barei[^"]*"[^>]*>(.*?)</td>', row_html, re.S)
        if m_barei:
            sex_age = _strip_tags(m_barei.group(1)) or "未確認"

        # Impost appears in a plain <td class="Txt_C"> right after Barei
        impost: float | None = None
        m_imp = re.search(r'<td[^>]*class="Txt_C"[^>]*>\s*([3456]\d(?:\.\d)?)\s*</td>', row_html)
        if m_imp:
            impost = float(m_imp.group(1))

        jockey = "未確認"
        m_j = re.search(r'<td[^>]*class="[^"]*Jockey[^"]*"[^>]*>(.*?)</td>', row_html, re.S)
        if m_j:
            jockey = _strip_tags(m_j.group(1)) or "未確認"

        trainer = "未確認"
        m_tr = re.search(r'<td[^>]*class="[^"]*Trainer[^"]*"[^>]*>(.*?)</td>', row_html, re.S)
        if m_tr:
            trainer = _strip_tags(m_tr.group(1)) or "未確認"

        body_weight: int | None = None
        weight_diff: int | None = None
        weight_raw = "未確認"
        m_wt = re.search(r'<td[^>]*class="[^"]*Weight[^"]*"[^>]*>(.*?)</td>', row_html, re.S)
        if m_wt:
            w_txt = _strip_tags(m_wt.group(1))
            if w_txt and w_txt != "--":
                weight_raw = w_txt.replace(" ", "")
                m_wval = re.search(r"(\d{3})\s*\(\s*([+\-]?\d+)\s*\)", w_txt)
                if m_wval:
                    body_weight = int(m_wval.group(1))
                    weight_diff = int(m_wval.group(2))
                else:
                    m_wonly = re.search(r"(\d{3})", w_txt)
                    if m_wonly:
                        body_weight = int(m_wonly.group(1))

        seen_horse_ids.add(horse_id)
        entries.append(
            {
                "post_no": post_no,
                "horse_no": horse_no,
                "horse_id": horse_id,
                "name": horse_name,
                "sex_age": sex_age,
                "impost": impost,
                "jockey": jockey,
                "trainer": trainer,
                "body_weight": body_weight,
                "weight_diff": weight_diff,
                "weight_raw": weight_raw,
                "career_url": f"https://db.netkeiba.com/horse/result/{horse_id}/",
            }
        )

    entries.sort(key=lambda e: (e["horse_no"] if e["horse_no"] is not None else 999, e["name"]))

    return {
        "race_id": race_id,
        "source_url": f"https://race.netkeiba.com/race/shutuba.html?race_id={race_id}",
        "race_name": race_name,
        "race_data01": race_data01,
        "race_data02": race_data02,
        "post_time": post_time,
        "venue": venue,
        "surface": surface,
        "distance": distance,
        "turn": turn,
        "going": going,
        "field_size": len(entries),
        "entries": entries,
    }


def _normalize_col_name(raw_header: str) -> str:
    return "".join(raw_header.split())


def _map_career_columns(header_row: list[dict[str, str]]) -> dict[str, int]:
    """Dynamically map netkeiba db_h_race_results header columns with 33-col fallback."""
    col_map: dict[str, int] = {}
    for idx, cell in enumerate(header_row):
        h = _normalize_col_name(cell["text"])
        if h == "日付":
            col_map["date"] = idx
        elif h == "開催":
            col_map["venue"] = idx
        elif h == "天気":
            col_map["weather"] = idx
        elif h == "レース名":
            col_map["race_name"] = idx
        elif h == "頭数":
            col_map["field_size"] = idx
        elif h == "着順":
            col_map["rank"] = idx
        elif h == "騎手":
            col_map["jockey"] = idx
        elif h == "斤量":
            col_map["impost"] = idx
        elif h == "距離":
            col_map["distance_str"] = idx
        elif h == "馬場":
            col_map["going"] = idx
        elif h == "タイム":
            col_map["time"] = idx
        elif h == "着差":
            col_map["margin"] = idx
        elif h == "通過":
            col_map["passing"] = idx
        elif h == "ペース":
            col_map["pace"] = idx
        elif h == "上り":
            col_map["last3f"] = idx
        elif h == "馬体重":
            col_map["body_weight"] = idx
    return col_map


def parse_horse_career_html(html: str) -> list[dict[str, Any]]:
    """Parse db.netkeiba.com horse/result/<id>/ career table into structured runs."""
    parser = _SimpleTableParser("db_h_race_results")
    parser.feed(html)
    parser.close()
    if not parser.rows:
        return []

    header_row = parser.rows[0]
    col_map = _map_career_columns(header_row)
    defaults = {
        "date": 0,
        "venue": 1,
        "weather": 2,
        "race_name": 4,
        "field_size": 6,
        "rank": 11,
        "jockey": 12,
        "impost": 13,
        "distance_str": 14,
        "going": 16,
        "time": 18,
        "margin": 19,
        "passing": 25,
        "pace": 26,
        "last3f": 27,
        "body_weight": 28,
    }
    for k, v in defaults.items():
        col_map.setdefault(k, v)

    runs: list[dict[str, Any]] = []
    for row in parser.rows[1:]:
        if len(row) < 15:
            continue

        def get_cell(key: str) -> str:
            idx = col_map[key]
            return row[idx]["text"] if idx < len(row) else ""

        date_str = get_cell("date")
        if not re.match(r"\d{4}/\d{1,2}/\d{1,2}", date_str):
            continue

        raw_venue = get_cell("venue")
        venue_clean = re.sub(r"^\d+|\d+$", "", raw_venue).strip() or raw_venue

        dist_str = get_cell("distance_str")
        m_d = re.match(r"(芝|ダ|障)\s*(\d+)", dist_str)
        surface = "未確認"
        distance = None
        if m_d:
            surface = {"芝": "芝", "ダ": "ダート", "障": "障害"}.get(m_d.group(1), "未確認")
            distance = int(m_d.group(2))

        turn = "未確認"
        if venue_clean in LEFT_TURN_VENUES:
            turn = "左"
        elif venue_clean in RIGHT_TURN_VENUES:
            turn = "右"

        going_raw = get_cell("going").strip()
        going = {"良": "良", "稍": "稍重", "稍重": "稍重", "重": "重", "不": "不良", "不良": "不良"}.get(
            going_raw, going_raw or "未確認"
        )

        rank_raw = get_cell("rank").strip()
        rank = _safe_int(rank_raw) if rank_raw.isdigit() else None

        field_size = _safe_int(get_cell("field_size"))
        impost = _safe_float(get_cell("impost"))
        margin = _safe_float(get_cell("margin"))
        last3f = _safe_float(get_cell("last3f"))

        passing = get_cell("passing").strip()
        c1_pos = None
        c4_pos = None
        if passing:
            parts = [p for p in passing.split("-") if p.strip().isdigit()]
            if parts:
                c1_pos = int(parts[0])
                c4_pos = int(parts[-1])

        body_weight_raw = get_cell("body_weight").strip()
        body_weight_kg = None
        m_bw = re.search(r"(\d{3})", body_weight_raw)
        if m_bw:
            body_weight_kg = int(m_bw.group(1))

        pace_str = get_cell("pace").strip()
        front3f = None
        back3f = None
        pci = None
        pace_diff = None
        m_pace = re.match(r"(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)", pace_str)
        if m_pace:
            front3f = float(m_pace.group(1))
            back3f = float(m_pace.group(2))
            # Only treat as standard 3F-3F PCI when both halves are true 3F (600m) splits.
            is_even_200 = distance is None or (distance >= 1200 and distance % 200 == 0)
            if is_even_200 and 27.0 <= front3f <= 50.0 and 27.0 <= back3f <= 50.0:
                pci = round(50.0 * front3f / back3f, 2)
                pace_diff = round(front3f - back3f, 2)

        runs.append(
            {
                "date": date_str,
                "venue": venue_clean,
                "venue_raw": raw_venue,
                "weather": get_cell("weather").strip(),
                "race_name": get_cell("race_name").strip(),
                "field_size": field_size,
                "rank": rank,
                "rank_raw": rank_raw,
                "jockey": get_cell("jockey").strip(),
                "impost": impost,
                "distance_raw": dist_str,
                "surface": surface,
                "distance": distance,
                "turn": turn,
                "going": going,
                "time": get_cell("time").strip(),
                "margin": margin,
                "passing": passing,
                "c1_pos": c1_pos,
                "c4_pos": c4_pos,
                "pace": pace_str,
                "front3f": front3f,
                "back3f": back3f,
                "pci": pci,
                "pace_diff": pace_diff,
                "last3f": last3f,
                "body_weight": body_weight_raw,
                "body_weight_kg": body_weight_kg,
            }
        )
    return runs


def _count_record(runs: list[dict[str, Any]]) -> list[int]:
    rec = [0, 0, 0, 0]
    for r in runs:
        rk = r.get("rank")
        if rk is None:
            continue
        if rk == 1:
            rec[0] += 1
        elif rk == 2:
            rec[1] += 1
        elif rk == 3:
            rec[2] += 1
        else:
            rec[3] += 1
    return rec


def _fmt_record(rec: list[int], zero_tag: str | None = None) -> str:
    base = f"[{rec[0]}-{rec[1]}-{rec[2]}-{rec[3]}]"
    if sum(rec) == 0 and zero_tag:
        return f"{base} ({zero_tag})"
    return base


def aggregate_horse_stats(
    runs: list[dict[str, Any]],
    target_surface: str,
    target_distance: int | None,
    target_venue: str,
    target_turn: str,
    race_date: str | None = None,
    current_impost: float | None = None,
    current_jockey: str | None = None,
    current_body_weight: int | None = None,
) -> dict[str, Any]:
    """Deterministically compute venue/distance/going/turn records and quantitative metrics."""
    finished_runs = [r for r in runs if r.get("rank") is not None]

    total_rec = _count_record(finished_runs)
    surf_runs = (
        [r for r in finished_runs if r["surface"] == target_surface]
        if target_surface in ("芝", "ダート", "障害")
        else finished_runs
    )
    venue_runs = [r for r in surf_runs if r["venue"] == target_venue]
    dist_runs = (
        [r for r in surf_runs if r["distance"] == target_distance]
        if target_distance is not None
        else []
    )
    vd_runs = (
        [r for r in venue_runs if r["distance"] == target_distance]
        if target_distance is not None
        else []
    )
    turn_runs = (
        [r for r in surf_runs if r["turn"] == target_turn]
        if target_turn in ("左", "右")
        else []
    )

    if target_venue in STEEP_SLOPE_VENUES:
        target_slope_type = "急坂"
        slope_runs = [r for r in surf_runs if r["venue"] in STEEP_SLOPE_VENUES]
    elif target_venue in FLAT_VENUES:
        target_slope_type = "平坦"
        slope_runs = [r for r in surf_runs if r["venue"] in FLAT_VENUES]
    else:
        target_slope_type = "未確認"
        slope_runs = []

    slope_record = (
        _fmt_record(_count_record(slope_runs), f"初{target_slope_type}")
        if target_slope_type in ("急坂", "平坦")
        else "未確認"
    )

    going_records = {
        g: _fmt_record(_count_record([r for r in surf_runs if r["going"] == g]))
        for g in ("良", "稍重", "重", "不良")
    }
    going_records["道悪計"] = _fmt_record(
        _count_record([r for r in surf_runs if r["going"] in ("稍重", "重", "不良")])
    )

    # Fresh / layoff (>=90 days since previous start) record
    fresh_runs: list[dict[str, Any]] = []
    for i in range(len(finished_runs) - 1):
        newer = finished_runs[i]
        older = finished_runs[i + 1]
        try:
            d_new = datetime.strptime(newer["date"], "%Y/%m/%d")
            d_old = datetime.strptime(older["date"], "%Y/%m/%d")
            if (d_new - d_old).days >= 90:
                fresh_runs.append(newer)
        except (ValueError, KeyError):
            continue
    fresh_record = _fmt_record(_count_record(fresh_runs), "鉄砲歴なし")

    last5 = finished_runs[:5]
    margins = [r["margin"] for r in last5 if r.get("margin") is not None]
    last3fs = [r["last3f"] for r in last5 if r.get("last3f") is not None]
    c1_ratios = [
        r["c1_pos"] / r["field_size"]
        for r in last5
        if r.get("c1_pos") is not None and r.get("field_size") and r["field_size"] > 0
    ]
    c4_ratios = [
        r["c4_pos"] / r["field_size"]
        for r in last5
        if r.get("c4_pos") is not None and r.get("field_size") and r["field_size"] > 0
    ]
    front_lead_count_last5 = sum(
        1 for r in last5 if r.get("c1_pos") is not None and r["c1_pos"] <= 2
    )
    pos_gains = [
        r["c1_pos"] - r["c4_pos"]
        for r in last5
        if r.get("c1_pos") is not None and r.get("c4_pos") is not None
    ]
    pcis = [r["pci"] for r in last5 if r.get("pci") is not None]
    pace_diffs = [r["pace_diff"] for r in last5 if r.get("pace_diff") is not None]

    avg_margin_last5 = round(sum(margins) / len(margins), 2) if margins else None
    avg_last3f_last5 = round(sum(last3fs) / len(last3fs), 2) if last3fs else None
    avg_c1_ratio = round(sum(c1_ratios) / len(c1_ratios), 3) if c1_ratios else None
    avg_c4_ratio = round(sum(c4_ratios) / len(c4_ratios), 3) if c4_ratios else None
    avg_position_gain_last5 = round(sum(pos_gains) / len(pos_gains), 2) if pos_gains else None
    avg_pci = round(sum(pcis) / len(pcis), 2) if pcis else None
    avg_pace_diff = round(sum(pace_diffs) / len(pace_diffs), 2) if pace_diffs else None

    if avg_c4_ratio is None:
        running_style = "未確認"
    elif avg_c4_ratio <= 0.22:
        running_style = "逃げ・先行"
    elif avg_c4_ratio <= 0.45:
        running_style = "先行・好位"
    elif avg_c4_ratio <= 0.70:
        running_style = "差し"
    else:
        running_style = "追込"

    impost_diff = None
    days_since_last = None
    rotation_label = "未確認"
    distance_change: int | None = None
    distance_change_label = "未確認"
    surface_change = "未確認"
    prev_jockey = "未確認"
    jockey_changed: bool | None = None
    if finished_runs:
        prev = finished_runs[0]
        if current_impost is not None and prev.get("impost") is not None:
            impost_diff = round(current_impost - prev["impost"], 1)
        if target_distance is not None and prev.get("distance") is not None:
            distance_change = target_distance - int(prev["distance"])
            if distance_change > 0:
                distance_change_label = f"延長+{distance_change}m"
            elif distance_change < 0:
                distance_change_label = f"短縮{distance_change}m"
            else:
                distance_change_label = "同距離"
        prev_surf = prev.get("surface")
        if (
            target_surface in ("芝", "ダート", "障害")
            and prev_surf in ("芝", "ダート", "障害")
        ):
            surface_change = "継続" if prev_surf == target_surface else f"{prev_surf}→{target_surface}"
        prev_jockey = prev.get("jockey") or "未確認"
        if current_jockey:
            matched = _jockeys_match(current_jockey, prev_jockey)
            if matched is not None:
                jockey_changed = not matched
        if race_date:
            try:
                d_curr = datetime.strptime(race_date.replace("-", "/"), "%Y/%m/%d")
                d_prev = datetime.strptime(prev["date"], "%Y/%m/%d")
                days_since_last = (d_curr - d_prev).days
                weeks = max(0, (days_since_last // 7) - 1)
                if days_since_last < 7:
                    rotation_label = f"連闘/中{days_since_last}日"
                else:
                    rotation_label = f"中{weeks}週 ({days_since_last}日)"
            except ValueError:
                pass

    if current_jockey and _normalize_jockey_name(current_jockey):
        j_runs = [r for r in finished_runs if _jockeys_match(current_jockey, r.get("jockey", "")) is True]
        jockey_combo_record = _fmt_record(_count_record(j_runs), "初騎乗")
    else:
        jockey_combo_record = "未確認"

    good_weights = [
        r["body_weight_kg"]
        for r in finished_runs
        if r.get("rank") is not None and r["rank"] <= 3 and r.get("body_weight_kg") is not None
    ]
    if good_weights:
        good_weight_min = min(good_weights)
        good_weight_max = max(good_weights)
        good_weight_range = (
            f"{good_weight_min}kg"
            if good_weight_min == good_weight_max
            else f"{good_weight_min}〜{good_weight_max}kg"
        )
        if current_body_weight is not None:
            if current_body_weight > good_weight_max:
                weight_vs_good_range = f"レンジ上限+{current_body_weight - good_weight_max}kg"
            elif current_body_weight < good_weight_min:
                weight_vs_good_range = f"レンジ下限-{good_weight_min - current_body_weight}kg"
            else:
                weight_vs_good_range = "適正レンジ内"
        else:
            weight_vs_good_range = "未確認"
    else:
        good_weight_min = None
        good_weight_max = None
        good_weight_range = "未確認"
        weight_vs_good_range = "未確認"

    hidden_form_flags: list[str] = []
    for r in finished_runs[:3]:
        rk = r["rank"]
        mg = r.get("margin")
        c4 = r.get("c4_pos")
        fs = r.get("field_size")
        l3 = r.get("last3f")
        if rk is not None and rk >= 4 and mg is not None and mg <= 0.6:
            hidden_form_flags.append(
                f"{r['date']} {r['race_name']} {rk}着も着差{mg:+.1f}秒差と僅差"
            )
        elif rk is not None and rk >= 4 and c4 and fs and c4 / fs >= 0.55 and l3 and l3 <= 36.5:
            hidden_form_flags.append(
                f"{r['date']} {r['race_name']} 4角{c4}/{fs}番手から上がり{l3:.1f}秒"
            )

    last3_runs = [
        {
            "date": r["date"],
            "venue": r["venue"],
            "race_name": r["race_name"],
            "distance": r["distance_raw"],
            "going": r["going"],
            "rank": r["rank_raw"],
            "field_size": r.get("field_size"),
            "margin": r["margin"],
            "passing": r["passing"],
            "last3f": r["last3f"],
            "pace": r["pace"],
            "pci": r["pci"],
            "jockey": r.get("jockey", ""),
            "impost": r.get("impost"),
            "body_weight": r.get("body_weight", ""),
        }
        for r in runs[:3]
    ]

    return {
        "total_runs_parsed": len(finished_runs),
        "total_record": _fmt_record(total_rec),
        "surface_record": _fmt_record(_count_record(surf_runs)),
        "venue_record": _fmt_record(_count_record(venue_runs), "初コース"),
        "distance_record": _fmt_record(_count_record(dist_runs), "初距離"),
        "venue_distance_record": _fmt_record(_count_record(vd_runs), "同コース距離初"),
        "turn_record": _fmt_record(
            _count_record(turn_runs), f"初{target_turn}回り" if target_turn in ("左", "右") else None
        ),
        "target_slope_type": target_slope_type,
        "slope_record": slope_record,
        "fresh_record": fresh_record,
        "going_records": going_records,
        "running_style": running_style,
        "avg_corner1_ratio_last5": avg_c1_ratio,
        "avg_corner4_ratio_last5": avg_c4_ratio,
        "front_lead_count_last5": front_lead_count_last5,
        "avg_position_gain_last5": avg_position_gain_last5,
        "avg_margin_last5": avg_margin_last5,
        "avg_last3f_last5": avg_last3f_last5,
        "avg_pci_last5": avg_pci,
        "avg_pace_diff_last5": avg_pace_diff,
        "impost_diff": impost_diff,
        "distance_change": distance_change,
        "distance_change_label": distance_change_label,
        "surface_change": surface_change,
        "prev_jockey": prev_jockey,
        "jockey_changed": jockey_changed,
        "jockey_combo_record": jockey_combo_record,
        "good_weight_min": good_weight_min,
        "good_weight_max": good_weight_max,
        "good_weight_range": good_weight_range,
        "weight_vs_good_range": weight_vs_good_range,
        "days_since_last_race": days_since_last,
        "rotation_label": rotation_label,
        "hidden_form_flags": hidden_form_flags,
        "last3_runs": last3_runs,
    }


def parse_result_summary_html(html: str, race_id: str) -> dict[str, Any]:
    """Parse race result.html to extract track condition and top finishers for bias checks."""
    m_d1 = re.search(r'class="[^"]*RaceData01[^"]*"[^>]*>(.*?)</div>', html, re.S)
    d1 = _strip_tags(m_d1.group(1)) if m_d1 else ""
    m_name = re.search(r'class="[^"]*RaceName[^"]*"[^>]*>(.*?)</', html, re.S)
    race_name = _strip_tags(m_name.group(1)) if m_name else ""

    surface = "未確認"
    distance = None
    m_dist = re.search(r"(芝|ダ|障)\s*(\d{3,4})\s*m?", d1)
    if m_dist:
        surface = {"芝": "芝", "ダ": "ダート", "障": "障害"}.get(m_dist.group(1), "未確認")
        distance = int(m_dist.group(2))

    going = "未確認"
    m_g = re.search(r"\b(良|稍重|稍|重|不良)\b", d1)
    if m_g:
        going = {"稍": "稍重", "不": "不良"}.get(m_g.group(1), m_g.group(1))

    parser = _SimpleTableParser("RaceTable01")
    parser.feed(html)
    parser.close()

    finishers: list[dict[str, Any]] = []
    if len(parser.rows) > 1:
        for row in parser.rows[1:]:
            if len(row) < 13:
                continue
            rk = _safe_int(row[0]["text"])
            post_no = _safe_int(row[1]["text"])
            horse_no = _safe_int(row[2]["text"])
            name = row[3]["text"]
            time_str = row[7]["text"]
            pop = _safe_int(row[9]["text"])
            odds = _safe_float(row[10]["text"])
            last3f = _safe_float(row[11]["text"])
            passing = row[12]["text"]
            c4 = None
            if passing:
                parts = [p for p in passing.split("-") if p.strip().isdigit()]
                if parts:
                    c4 = int(parts[-1])
            if rk is not None:
                finishers.append(
                    {
                        "rank": rk,
                        "post_no": post_no,
                        "horse_no": horse_no,
                        "name": name,
                        "time": time_str,
                        "popularity": pop,
                        "odds": odds,
                        "last3f": last3f,
                        "passing": passing,
                        "c4_pos": c4,
                    }
                )

    return {
        "race_id": race_id,
        "race_no": int(race_id[-2:]),
        "race_name": race_name,
        "surface": surface,
        "distance": distance,
        "going": going,
        "field_size": len(finishers),
        "top3": [f for f in finishers if f["rank"] <= 3],
    }


def compute_same_day_bias(
    earlier_races: list[dict[str, Any]], target_surface: str
) -> dict[str, Any]:
    """Aggregate deterministic same-day track bias from earlier completed races."""
    same_surface = [
        r for r in earlier_races if r.get("top3") and (not target_surface or r.get("surface") == target_surface)
    ]
    going_progression = [
        f"{r['race_no']}R({r['surface']}{r['distance']}): {r['going']}"
        for r in sorted(earlier_races, key=lambda x: x["race_no"])
        if r.get("going") and r["going"] != "未確認"
    ]

    winners_c4: list[int] = []
    winner_c4_1st_count = 0
    winner_last3fs: list[float] = []
    top3_inner_posts = 0
    top3_outer_posts = 0
    top3_closer_count = 0
    top2_front_runners = 0
    top2_count = 0

    for r in same_surface:
        for f in r["top3"]:
            if f["post_no"] is not None:
                if f["post_no"] <= 4:
                    top3_inner_posts += 1
                else:
                    top3_outer_posts += 1
            if f["c4_pos"] is not None and f["c4_pos"] >= 7:
                top3_closer_count += 1
            if f["rank"] == 1:
                if f["c4_pos"] is not None:
                    winners_c4.append(f["c4_pos"])
                    if f["c4_pos"] == 1:
                        winner_c4_1st_count += 1
                if f.get("last3f") is not None:
                    winner_last3fs.append(f["last3f"])
            if f["rank"] <= 2 and f["c4_pos"] is not None:
                top2_count += 1
                if f["c4_pos"] <= 4:
                    top2_front_runners += 1

    return {
        "target_surface": target_surface,
        "sample_races": len(same_surface),
        "going_progression": going_progression,
        "avg_winner_c4_pos": round(sum(winners_c4) / len(winners_c4), 2) if winners_c4 else None,
        "winner_c4_1st_count": winner_c4_1st_count,
        "avg_winner_last3f": round(sum(winner_last3fs) / len(winner_last3fs), 2) if winner_last3fs else None,
        "top3_inner_post_count": top3_inner_posts,
        "top3_outer_post_count": top3_outer_posts,
        "top3_closer_count": top3_closer_count,
        "top2_c4_within4_rate": round(top2_front_runners / top2_count, 3) if top2_count else None,
        "races": [
            {
                "race_no": r["race_no"],
                "distance": r["distance"],
                "going": r["going"],
                "winner": r["top3"][0] if r["top3"] else None,
            }
            for r in same_surface
        ],
    }


def _normalize_odds_key(bet_type: str, selection: str) -> tuple[str, str]:
    """Normalize ticket (bet_type, selection) into netkeiba API payload (type_key, combo_key)."""
    bt = bet_type.strip()
    if bt not in ODDS_KEY_IN_PAYLOAD:
        raise ValueError(f"オッズAPI未対応の券種です: {bet_type}")
    payload_type = ODDS_KEY_IN_PAYLOAD[bt]
    nums = [int(n) for n in re.findall(r"\d+", selection)]
    expected_len = 1 if payload_type in ("1", "2") else (2 if payload_type in ("4", "5", "6") else 3)
    if len(nums) != expected_len:
        raise ValueError(f"買い目 '{selection}' の馬番数が {bt} ({expected_len}頭) と一致しません。")
    if bt in UNORDERED_BET_TYPES:
        nums = sorted(nums)
    combo_key = "".join(f"{n:02d}" for n in nums)
    return payload_type, combo_key


def lookup_ticket_odds(
    odds_payloads: dict[int, dict[str, Any]], bet_type: str, selection: str
) -> dict[str, Any]:
    """Look up live official odds for a specific ticket from fetched JRA odds payloads."""
    api_type = ODDS_TYPE_MAP.get(bet_type.strip())
    if api_type is None:
        return {"type": bet_type, "selection": selection, "found": False, "error": f"未対応券種: {bet_type}"}

    payload_type, combo_key = _normalize_odds_key(bet_type, selection)
    raw_resp = odds_payloads.get(api_type, {})
    data = raw_resp.get("data") or {}
    official_dt = data.get("official_datetime", "未確認")
    odds_map = (data.get("odds") or {}).get(payload_type) or {}
    entry = odds_map.get(combo_key)
    if not entry:
        return {
            "type": bet_type,
            "selection": selection,
            "combo_key": combo_key,
            "official_datetime": official_dt,
            "found": False,
            "odds": None,
        }

    o1 = _safe_float(str(entry[0])) if len(entry) > 0 else None
    o2 = _safe_float(str(entry[1])) if len(entry) > 1 else None
    pop = _safe_int(str(entry[2])) if len(entry) > 2 else None

    res: dict[str, Any] = {
        "type": bet_type,
        "selection": selection,
        "combo_key": combo_key,
        "official_datetime": official_dt,
        "found": True,
        "odds": o1,
        "popularity": pop,
    }
    if payload_type in ("2", "5"):
        res["min_odds"] = o1
        res["max_odds"] = o2
    return res


def fetch_jra_odds(
    race_id: str, types: tuple[int, ...] = (1, 4, 5, 6, 7, 8)
) -> dict[int, dict[str, Any]]:
    """Fetch official netkeiba public JRA odds JSON payloads in parallel."""
    results: dict[int, dict[str, Any]] = {}

    def _fetch_one(t: int) -> tuple[int, dict[str, Any]]:
        url = f"https://race.netkeiba.com/api/api_get_jra_odds.html?race_id={race_id}&type={t}&action=init&sort=odds"
        _, _, raw = fvs._http_get_bytes(url)
        return t, json.loads(raw.decode("utf-8", errors="replace"))

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_fetch_one, t) for t in types]
        for fut in as_completed(futures):
            try:
                t, payload = fut.result()
                results[t] = payload
            except (HTTPError, URLError, json.JSONDecodeError, ValueError, OSError):
                pass
    return results


def _summarize_odds(odds_payloads: dict[int, dict[str, Any]], entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Attach win/place odds to entries and return concise live odds metadata."""
    name_by_no = {e["horse_no"]: e["name"] for e in entries if e.get("horse_no") is not None}
    type1 = odds_payloads.get(1, {}).get("data") or {}
    official_dt = type1.get("official_datetime", "未確認")
    win_map = (type1.get("odds") or {}).get("1") or {}
    place_map = (type1.get("odds") or {}).get("2") or {}

    win_table: list[dict[str, Any]] = []
    for k, val in win_map.items():
        hno = int(k) if k.isdigit() else None
        odds_val = _safe_float(str(val[0])) if val else None
        pop = _safe_int(str(val[2])) if len(val) > 2 else None
        p_val = place_map.get(k)
        p_min = _safe_float(str(p_val[0])) if p_val else None
        p_max = _safe_float(str(p_val[1])) if p_val and len(p_val) > 1 else None
        if hno is not None and odds_val is not None:
            win_table.append(
                {
                    "horse_no": hno,
                    "name": name_by_no.get(hno, ""),
                    "win_odds": odds_val,
                    "place_odds_min": p_min,
                    "place_odds_max": p_max,
                    "popularity": pop,
                }
            )
    win_table.sort(key=lambda x: (x["popularity"] if x["popularity"] is not None else 999, x["horse_no"]))

    available_types = {
        k: len((v.get("data") or {}).get("odds") or {})
        for k, v in odds_payloads.items()
        if v.get("status") == "result"
    }
    return {
        "official_datetime": official_dt,
        "available_api_types": sorted(available_types.keys()),
        "win_place_odds": win_table,
    }


def fetch_race_bundle(
    race_id: str,
    venue_override: str | None = None,
    race_date: str | None = None,
    include_odds: bool = False,
    include_earlier_races: bool = False,
) -> dict[str, Any]:
    """Fetch shutuba, all horses' career stats, JMA weather, optional live odds and same-day bias."""
    shutuba_url = f"https://race.netkeiba.com/race/shutuba.html?race_id={race_id}"
    st, ct, raw = fvs._http_get_bytes(shutuba_url)
    enc = fvs._detect_encoding(raw, ct)
    shutuba_html = raw.decode(enc, errors="replace")
    shutuba = parse_shutuba_html(shutuba_html, race_id)

    venue = venue_override or shutuba["venue"]
    target_surface = shutuba["surface"]
    target_distance = shutuba["distance"]
    target_turn = shutuba["turn"]

    # Fetch JMA official weather JSON
    weather_jma: dict[str, Any] | None = None
    weather_error: str | None = None
    if venue and venue != "未確認":
        try:
            weather_jma = fvs.fetch_jma_venue(venue)
        except (ValueError, HTTPError, URLError, json.JSONDecodeError, OSError) as exc:
            weather_error = str(exc)

    # Fetch each horse's career table politely in parallel
    def _fetch_horse_career(entry: dict[str, Any]) -> tuple[str, list[dict[str, Any]] | None, str | None]:
        time.sleep(0.03)
        try:
            _, h_ct, h_raw = fvs._http_get_bytes(entry["career_url"])
            h_enc = fvs._detect_encoding(h_raw, h_ct)
            h_html = h_raw.decode(h_enc, errors="replace")
            return entry["horse_id"], parse_horse_career_html(h_html), None
        except (HTTPError, URLError, ValueError, OSError) as exc:
            return entry["horse_id"], None, str(exc)

    career_by_id: dict[str, list[dict[str, Any]]] = {}
    career_errors: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(_fetch_horse_career, e) for e in shutuba["entries"]]
        for fut in as_completed(futures):
            hid, runs, err = fut.result()
            if err:
                career_errors[hid] = err
            elif runs is not None:
                career_by_id[hid] = runs

    horses: list[dict[str, Any]] = []
    for e in shutuba["entries"]:
        hid = e["horse_id"]
        runs = career_by_id.get(hid, [])
        stats = (
            aggregate_horse_stats(
                runs,
                target_surface=target_surface,
                target_distance=target_distance,
                target_venue=venue,
                target_turn=target_turn,
                race_date=race_date,
                current_impost=e["impost"],
                current_jockey=e["jockey"],
                current_body_weight=e["body_weight"],
            )
            if hid in career_by_id
            else {"error": career_errors.get(hid, "取得失敗")}
        )
        horses.append({**e, "transport": _classify_transport(e["trainer"], venue), "stats": stats})

    odds_summary: dict[str, Any] | None = None
    if include_odds:
        payloads = fetch_jra_odds(race_id, types=(1, 4, 5, 6, 7, 8))
        odds_summary = _summarize_odds(payloads, shutuba["entries"])
        win_by_no = {w["horse_no"]: w for w in odds_summary["win_place_odds"]}
        for h in horses:
            w_info = win_by_no.get(h["horse_no"])
            if w_info:
                h["win_odds"] = w_info["win_odds"]
                h["popularity"] = w_info["popularity"]
                h["place_odds_min"] = w_info["place_odds_min"]
                h["place_odds_max"] = w_info["place_odds_max"]

    same_day_bias: dict[str, Any] | None = None
    if include_earlier_races:
        target_r = int(race_id[-2:])
        earlier_ids = [f"{race_id[:-2]}{r:02d}" for r in range(1, target_r)]
        earlier_results: list[dict[str, Any]] = []

        def _fetch_res(rid: str) -> dict[str, Any] | None:
            time.sleep(0.08)
            try:
                url = f"https://race.netkeiba.com/race/result.html?race_id={rid}"
                _, r_ct, r_raw = fvs._http_get_bytes(url)
                r_enc = fvs._detect_encoding(r_raw, r_ct)
                return parse_result_summary_html(r_raw.decode(r_enc, errors="replace"), rid)
            except (HTTPError, URLError, ValueError, OSError):
                return None

        if earlier_ids:
            with ThreadPoolExecutor(max_workers=4) as pool:
                for res in pool.map(_fetch_res, earlier_ids):
                    if res is not None:
                        earlier_results.append(res)
        same_day_bias = compute_same_day_bias(earlier_results, target_surface)

    return {
        "race": {
            "race_id": race_id,
            "race_name": shutuba["race_name"],
            "venue": venue,
            "surface": target_surface,
            "distance": target_distance,
            "turn": target_turn,
            "going": shutuba["going"],
            "post_time": shutuba["post_time"],
            "field_size": shutuba["field_size"],
            "race_data01": shutuba["race_data01"],
            "race_data02": shutuba["race_data02"],
            "source_url": shutuba["source_url"],
        },
        "weather_jma": weather_jma,
        "weather_error": weather_error,
        "same_day_bias": same_day_bias,
        "odds_summary": odds_summary,
        "horses": horses,
    }


def format_bundle_markdown(bundle: dict[str, Any]) -> str:
    """Format the deterministic race bundle into compact, Stage-2-ready Japanese Markdown."""
    race = bundle["race"]
    lines = [
        f"# 決定論的レースデータバンドル: {race['race_name']} (`{race['race_id']}`)",
        f"- **条件**: {race['venue']} / {race['surface']}{race['distance'] or '未確認'}m / {race['turn']}回り / 発走 {race['post_time']} / 発表馬場 `{race['going']}` / {race['field_size']}頭",
        f"- **詳細**: {race['race_data02']}",
        f"- **一次出典**: {race['source_url']}",
        "",
    ]

    if bundle.get("weather_jma"):
        lines.append(fvs.format_jma_markdown(bundle["weather_jma"]))
        lines.append("")
    elif bundle.get("weather_error"):
        lines.append(f"- **気象庁JSON取得エラー**: {bundle['weather_error']}")
        lines.append("")

    bias = bundle.get("same_day_bias")
    if bias:
        lines.append(f"### 当日先行レース・トラックバイアス実測（{bias['target_surface']} {bias['sample_races']}R集計）")
        if bias["going_progression"]:
            lines.append("- **馬場状態推移**: " + " / ".join(bias["going_progression"]))
        lines.append(
            f"- **3着以内枠順分布**: 内枠(1〜4枠) `{bias['top3_inner_post_count']}頭` vs 外枠(5〜8枠) `{bias['top3_outer_post_count']}頭`"
        )
        if bias["avg_winner_c4_pos"] is not None:
            lines.append(f"- **勝ち馬平均4角通過順**: `{bias['avg_winner_c4_pos']}`番手（4角先頭逃げ切り `{bias.get('winner_c4_1st_count', 0)}` 勝）")
        if bias["top2_c4_within4_rate"] is not None:
            lines.append(f"- **連対馬の4角4番手以内率**: `{bias['top2_c4_within4_rate'] * 100:.1f}%` / **4角7番手以下からの3着内**: `{bias.get('top3_closer_count', 0)}頭`")
        if bias.get("avg_winner_last3f") is not None:
            lines.append(f"- **勝ち馬平均上り3F**: `{bias['avg_winner_last3f']:.2f}秒`")
        lines.append("")

    odds_sum = bundle.get("odds_summary")
    if odds_sum:
        lines.append(
            f"### 公式リアルタイムオッズ要約（時刻: `{odds_sum['official_datetime']}` / 取得API: `{odds_sum['available_api_types']}`）"
        )
        lines.append("")

    lines.append("### 出走馬・決定論的集計一覧")
    lines.append(
        "| 枠 | 馬番 | 馬名 | 性齢 | 斤量 | 騎手 | 馬体重 | オッズ(人気) | 脚質 | 開催場 | 同距離 | 同条件 | 回り | 道悪 | 平均着差(5) | 上り3F(5) | PCI(5) |"
    )
    lines.append("|---:|---:|---|---|---:|---|---|---|---|---|---|---|---|---|---:|---:|---:|")

    for h in bundle["horses"]:
        st = h.get("stats") or {}
        if "error" in st:
            lines.append(
                f"| {h['post_no'] or '-'} | {h['horse_no'] or '-'} | {h['name']} | {h['sex_age']} | {h['impost'] or '-'} | {h['jockey']} | {h['weight_raw']} | - | 未確認 | 未確認 | 未確認 | 未確認 | 未確認 | 未確認 | - | - | - |"
            )
            continue
        odds_str = (
            f"{h['win_odds']:.1f} ({h['popularity']}人)"
            if h.get("win_odds") is not None
            else "未確認"
        )
        lines.append(
            "| {post} | {uma} | {name} | {sa} | {imp} | {jky} | {wt} | {odds} | {sty} | {ven} | {dst} | {vd} | {trn} | {bad} | {mg} | {l3} | {pci} |".format(
                post=h["post_no"] if h["post_no"] is not None else "-",
                uma=h["horse_no"] if h["horse_no"] is not None else "-",
                name=h["name"],
                sa=h["sex_age"],
                imp=h["impost"] if h["impost"] is not None else "-",
                jky=h["jockey"],
                wt=h["weight_raw"],
                odds=odds_str,
                sty=st["running_style"],
                ven=st["venue_record"],
                dst=st["distance_record"],
                vd=st["venue_distance_record"],
                trn=st["turn_record"],
                bad=st["going_records"]["道悪計"],
                mg=f"{st['avg_margin_last5']:+.2f}" if st["avg_margin_last5"] is not None else "-",
                l3=f"{st['avg_last3f_last5']:.2f}" if st["avg_last3f_last5"] is not None else "-",
                pci=f"{st['avg_pci_last5']:.1f}" if st["avg_pci_last5"] is not None else "-",
            )
        )

    hidden_notes = [
        (h["horse_no"], h["name"], h["stats"]["hidden_form_flags"])
        for h in bundle["horses"]
        if h.get("stats", {}).get("hidden_form_flags")
    ]
    if hidden_notes:
        lines.append("")
        lines.append("### 近走「隠れ好走」自動検知フラグ")
        for hno, name, flags in hidden_notes:
            lines.append(f"- **{hno} {name}**: " + " / ".join(flags))

    lines.append("")
    lines.append("### 条件変化・展開先行力・騎手コンビ・ローテ・馬体重詳細")
    lines.append(
        "| 馬番 | 馬名 | 輸送 | ローテ | 距離・馬場替 | 斤量差 | 騎手(乗替/コンビ) | 初角率(逃回/ﾏｸﾘ) | 坂別 | 鉄砲 | 好走体重レンジ(比較) |"
    )
    lines.append("|---:|---|---|---|---|---:|---|---|---|---|---|")
    for h in bundle["horses"]:
        st = h.get("stats") or {}
        if "error" in st:
            lines.append(
                f"| {h['horse_no'] or '-'} | {h['name']} | {h.get('transport', '未確認')} | 未確認 | 未確認 | - | {h['jockey']} | 未確認 | 未確認 | 未確認 | 未確認 |"
            )
            continue
        dist_surf = st.get("distance_change_label", "未確認")
        if st.get("surface_change") not in (None, "継続", "未確認"):
            dist_surf += f" ({st['surface_change']})"
        imp_d = f"{st['impost_diff']:+.1f}" if st.get("impost_diff") is not None else "-"
        j_chg = "乗替" if st.get("jockey_changed") is True else ("継続" if st.get("jockey_changed") is False else "-")
        j_str = f"{h['jockey']}({j_chg} {st.get('jockey_combo_record', '未確認')})"
        c1_str = f"{st['avg_corner1_ratio_last5']:.2f}" if st.get("avg_corner1_ratio_last5") is not None else "-"
        gain_str = f"{st['avg_position_gain_last5']:+.1f}" if st.get("avg_position_gain_last5") is not None else "-"
        pace_pos = f"{c1_str} ({st.get('front_lead_count_last5', 0)}/{gain_str})"
        wt_str = st.get("good_weight_range", "未確認")
        if st.get("weight_vs_good_range") not in (None, "未確認"):
            wt_str += f" ({st['weight_vs_good_range']})"
        lines.append(
            f"| {h['horse_no'] or '-'} | {h['name']} | {h.get('transport', '未確認')} | {st.get('rotation_label', '未確認')} | {dist_surf} | {imp_d} | {j_str} | {pace_pos} | {st.get('slope_record', '未確認')} | {st.get('fresh_record', '未確認')} | {wt_str} |"
        )

    lines.append("")
    lines.append("### 出走馬 近3走詳細（クラス・着差・通過・上り・ペース）")
    for h in bundle["horses"]:
        st = h.get("stats") or {}
        runs3 = st.get("last3_runs") or []
        if not runs3:
            continue
        lines.append(f"- **{h['horse_no'] or '-'} {h['name']}**")
        for r in runs3:
            fs_str = f"/{r['field_size']}" if r.get("field_size") else ""
            mg_str = f"({r['margin']:+.1f}s)" if r.get("margin") is not None else ""
            l3_str = f"{r['last3f']:.1f}" if r.get("last3f") is not None else "-"
            pci_str = f"PCI:{r['pci']:.1f}" if r.get("pci") is not None else ""
            imp_str = f"{r['impost']}" if r.get("impost") is not None else "-"
            lines.append(
                f"  - `{r['date']}` {r['venue']} {r['race_name']} {r['distance']} {r['going']} **{r['rank']}{fs_str}着**{mg_str} 通過:{r['passing'] or '-'} 上り:{l3_str} {r['pace'] or '-'} {pci_str} {r.get('jockey') or '-'} {imp_str}kg {r.get('body_weight') or '-'}"
            )

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    _configure_utf8()
    parser = argparse.ArgumentParser(
        description="netkeiba出馬表・全馬DB・当日バイアス・気象庁JSON・公式オッズAPI一括取得ツール"
    )
    parser.add_argument("--race-id", required=True, help="12桁のnetkeiba race_id（例: 202607040211）")
    parser.add_argument("--venue", help="気象庁JSON取得用の競馬場名（省略時はrace_idから自動推定）")
    parser.add_argument("--race-date", help="開催日 YYYY-MM-DD（ローテ中何週の厳密計算用）")
    parser.add_argument("--include-odds", action="store_true", help="公式JRAオッズAPIを併せて取得")
    parser.add_argument(
        "--include-earlier-races", action="store_true", help="当日先行レースのトラックバイアスを集計"
    )
    parser.add_argument(
        "--lookup-odds",
        action="append",
        default=[],
        help="買い目指定で実オッズを逆引き（例: '馬連:11-12', '3連単:11->12->4'）",
    )
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    parser.add_argument("--output", help="出力結果をファイルに保存するパス")

    args = parser.parse_args(argv)
    try:
        if args.lookup_odds:
            specs: list[tuple[str, str]] = []
            needed_types: set[int] = set()
            for item in args.lookup_odds:
                if ":" not in item:
                    raise ValueError(f"--lookup-odds は '券種:買い目' 形式で指定してください: {item}")
                bt, sel = item.split(":", 1)
                bt = bt.strip()
                if bt not in ODDS_TYPE_MAP:
                    raise ValueError(f"未対応の券種です: {bt}")
                needed_types.add(ODDS_TYPE_MAP[bt])
                specs.append((bt, sel.strip()))

            payloads = fetch_jra_odds(args.race_id, types=tuple(sorted(needed_types)))
            looked_up = [lookup_ticket_odds(payloads, bt, sel) for bt, sel in specs]
            out_obj: Any = {"race_id": args.race_id, "lookups": looked_up}
            if args.format == "markdown":
                md_lines = [f"### 公式オッズ照会 (`{args.race_id}`)", "| 券種 | 買い目 | 公式オッズ | 人気 | 基準時刻 |", "|---|---|---:|---:|---|"]
                for row in looked_up:
                    if row["found"]:
                        o_str = f"{row['odds']:.1f}倍"
                        if "max_odds" in row and row["max_odds"] is not None:
                            o_str = f"{row['min_odds']:.1f}〜{row['max_odds']:.1f}倍"
                        md_lines.append(
                            f"| {row['type']} | {row['selection']} | {o_str} | {row['popularity'] or '-'} | `{row['official_datetime']}` |"
                        )
                    else:
                        md_lines.append(
                            f"| {row['type']} | {row['selection']} | 未確認/発売前 | - | `{row.get('official_datetime', '-')}` |"
                        )
                text_out = "\n".join(md_lines)
            else:
                text_out = json.dumps(out_obj, ensure_ascii=False, indent=2)
        else:
            bundle = fetch_race_bundle(
                race_id=args.race_id,
                venue_override=args.venue,
                race_date=args.race_date,
                include_odds=args.include_odds,
                include_earlier_races=args.include_earlier_races,
            )
            if args.format == "markdown":
                text_out = format_bundle_markdown(bundle)
            else:
                text_out = json.dumps(bundle, ensure_ascii=False, indent=2)

        if args.output:
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(text_out, encoding="utf-8")
        print(text_out)
        return 0
    except (ValueError, HTTPError, URLError, json.JSONDecodeError, OSError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
