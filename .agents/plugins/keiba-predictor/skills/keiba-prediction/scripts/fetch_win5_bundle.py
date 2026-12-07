#!/usr/bin/env python3
"""WIN5 5-race batch fetcher, 1st-place win-rate feature enricher, and chaos analyzer."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import importlib.util
import json
import math
from pathlib import Path
import re
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError

_SCRIPT_DIR = Path(__file__).resolve().parent


def _load_sibling(name: str):
    spec = importlib.util.spec_from_file_location(name, _SCRIPT_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


try:
    import fetch_verified_source as fvs  # type: ignore[no-redef]
except ImportError:
    fvs = _load_sibling("fetch_verified_source")

try:
    import fetch_race_bundle as frb  # type: ignore[no-redef]
except ImportError:
    frb = _load_sibling("fetch_race_bundle")


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except OSError:
                pass


def parse_japanese_yen(text: str) -> int | None:
    """Parse Japanese currency strings like '6億6308万1700円', '284万7590円', '1,200円' into int."""
    cleaned = "".join(str(text or "").split()).replace(",", "")
    if not cleaned or cleaned in ("-", "-円", "--"):
        return None
    if "円" not in cleaned and not re.search(r"[億万\d]", cleaned):
        return None

    m = re.search(r"(?:(\d+)億)?(?:(\d+)万)?(\d+)?円?", cleaned)
    if not m:
        return None
    oku, man, rest = m.groups()
    if oku is None and man is None and rest is None:
        return None
    total = (int(oku) if oku else 0) * 100_000_000
    total += (int(man) if man else 0) * 10_000
    total += int(rest) if rest else 0
    return total


def _strip_tags(fragment: str) -> str:
    txt = re.sub(r"<br\s*/?>", " ", fragment, flags=re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    return " ".join(txt.replace("&nbsp;", " ").split())


def parse_win5_page_html(html: str, source_url: str = "") -> dict[str, Any]:
    """Parse race.netkeiba.com/top/win5.html into date, carryover, 5 legs, and optional results."""
    # Date normalization (from query or heading text)
    target_date = "未確認"
    m_qdate = re.search(r"[?&]date=(\d{8})", source_url)
    if m_qdate:
        d = m_qdate.group(1)
        target_date = f"{d[0:4]}-{d[4:6]}-{d[6:8]}"
    else:
        m_jdate = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", html)
        if m_jdate:
            y, mo, da = int(m_jdate.group(1)), int(m_jdate.group(2)), int(m_jdate.group(3))
            target_date = f"{y:04d}-{mo:02d}-{da:02d}"

    # Carryover
    carryover_yen = 0
    m_co = re.search(r'class="[^"]*CarryOver_Txt[^"]*"[^>]*>(.*?)</p>', html, re.S | re.I)
    if m_co:
        val = parse_japanese_yen(_strip_tags(m_co.group(1)))
        if val is not None:
            carryover_yen = val
    else:
        m_co2 = re.search(r"キャリーオーバー.*?<td[^>]*>(.*?)</td>", html, re.S)
        if m_co2:
            val = parse_japanese_yen(_strip_tags(m_co2.group(1)))
            if val is not None:
                carryover_yen = val

    # Total votes & sales
    total_votes: int | None = None
    m_votes = re.search(r"<th[^>]*>発売票数</th>\s*<td[^>]*>(.*?)</td>", html, re.S)
    if m_votes:
        vt_txt = _strip_tags(m_votes.group(1)).replace(",", "")
        m_num = re.search(r"(\d+)票", vt_txt)
        if m_num:
            total_votes = int(m_num.group(1))

    total_sales_yen: int | None = None
    m_sales = re.search(r"<th[^>]*>発売金額</th>\s*<td[^>]*>(.*?)</td>", html, re.S)
    if m_sales:
        total_sales_yen = parse_japanese_yen(_strip_tags(m_sales.group(1)))

    # Ordered 5 race legs (preserve exact page appearance order: WIN1 .. WIN5)
    legs: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    m_tbl2 = re.search(r'<table[^>]*class="[^"]*win5raceresult2[^"]*"[^>]*>(.*?)</table>', html, re.S)
    search_scope = m_tbl2.group(1) if m_tbl2 else html
    for m_leg in re.finditer(
        r'<a[^>]*href="[^"]*race_id=(\d{12})[^"]*"[^>]*>(.*?)</a>', search_scope, re.S
    ):
        rid = m_leg.group(1)
        if rid in seen_ids:
            continue
        seen_ids.add(rid)
        label = _strip_tags(m_leg.group(2))
        ctx = frb.infer_race_context_from_id(rid)
        legs.append(
            {
                "leg_no": len(legs) + 1,
                "race_id": rid,
                "label": label,
                "venue": ctx["venue"],
                "race_no": ctx["race_no"],
            }
        )
        if len(legs) >= 5:
            break

    # Settled result & payout parsing (if already completed)
    winning_horse_nos: list[int] = []
    m_uma_wrap = re.search(r'class="Win5_UmabanWrap[^"]*"[^>]*>(.*?)</div>', html, re.S)
    if m_uma_wrap:
        winning_horse_nos = [
            int(n) for n in re.findall(r"<li[^>]*>\s*(\d+)\s*</li>", m_uma_wrap.group(1))
        ]

    winning_popularities: list[int] = []
    m_nin_wrap = re.search(r'class="Win5_NinkiWrap[^"]*"[^>]*>(.*?)</div>', html, re.S)
    if m_nin_wrap:
        winning_popularities = [
            int(n) for n in re.findall(r"(\d+)人気", _strip_tags(m_nin_wrap.group(1)))
        ]

    payout_yen: int | None = None
    m_pay = re.search(r'<tr[^>]*class="Result"[^>]*>\s*<th>払戻金</th>\s*<td>(.*?)</td>', html, re.S)
    if m_pay:
        payout_yen = parse_japanese_yen(_strip_tags(m_pay.group(1)))

    winning_tickets: int | None = None
    m_wt = re.search(r'<tr[^>]*class="Result"[^>]*>\s*<th>的中票数</th>\s*<td>(.*?)</td>', html, re.S)
    if m_wt:
        wt_txt = _strip_tags(m_wt.group(1)).replace(",", "")
        m_num = re.search(r"(\d+)票", wt_txt)
        if m_num:
            winning_tickets = int(m_num.group(1))

    remaining_tickets: list[int] = []
    if m_tbl2:
        m_rem_row = re.search(r"残り票数</td>(.*?)</tr>", m_tbl2.group(1), re.S)
        if m_rem_row:
            for td in re.findall(r"<td[^>]*>(.*?)</td>", m_rem_row.group(1), re.S):
                td_clean = _strip_tags(td).replace(",", "")
                m_n = re.search(r"(\d+)票", td_clean)
                if m_n:
                    remaining_tickets.append(int(m_n.group(1)))

    settled = len(winning_horse_nos) == 5 and payout_yen is not None

    return {
        "source_url": source_url,
        "target_date": target_date,
        "carryover_yen": carryover_yen,
        "total_votes": total_votes,
        "total_sales_yen": total_sales_yen,
        "settled": settled,
        "winning_horse_nos": winning_horse_nos,
        "winning_popularities": winning_popularities,
        "payout_yen": payout_yen,
        "winning_tickets": winning_tickets,
        "remaining_tickets": remaining_tickets,
        "legs": legs,
    }


def fetch_win5_page(date: str | None = None, idx: int = 0) -> dict[str, Any]:
    """Fetch and parse JRA WIN5 overview/result page from netkeiba."""
    if date:
        cleaned_date = re.sub(r"[^0-9]", "", date)
        if not re.fullmatch(r"\d{8}", cleaned_date):
            raise ValueError(f"--date は YYYYMMDD または YYYY-MM-DD で指定してください: {date}")
        url = f"https://race.netkeiba.com/top/win5.html?date={cleaned_date}"
    else:
        url = f"https://race.netkeiba.com/top/win5.html?idx={idx}"

    _, ct, raw = fvs._http_get_bytes(url)
    enc = fvs._detect_encoding(raw, ct)
    html = raw.decode(enc, errors="replace")
    return parse_win5_page_html(html, source_url=url)


def _parse_record_counts(rec_str: Any) -> tuple[int, int, int] | None:
    """Parse '[w-p2-p3-out] ...' into (wins, top3, total_runs)."""
    if not isinstance(rec_str, str):
        return None
    m = re.match(r"\[(\d+)-(\d+)-(\d+)-(\d+)\]", rec_str.strip())
    if not m:
        return None
    w, p2, p3, out = (int(x) for x in m.groups())
    total = w + p2 + p3 + out
    return w, (w + p2 + p3), total


def _safe_rate(num: int, den: int) -> float | None:
    return round(num / den, 3) if den > 0 else None


def enrich_leg_for_win5(bundle: dict[str, Any]) -> dict[str, Any]:
    """Compute 1st-place win rates, normalized market shares, entropy, and chaos label for a race bundle."""
    horses = bundle.get("horses") or []
    raw_probs: list[tuple[int, float]] = []

    for idx, h in enumerate(horses):
        st = h.get("stats") or {}
        if "error" in st:
            continue

        tot = _parse_record_counts(st.get("total_record"))
        surf = _parse_record_counts(st.get("surface_record"))
        ven = _parse_record_counts(st.get("venue_record"))
        dist = _parse_record_counts(st.get("distance_record"))

        tot_win_rate = _safe_rate(tot[0], tot[2]) if tot else None
        tot_place_rate = _safe_rate(tot[1], tot[2]) if tot else None
        gap = (
            round(tot_place_rate - tot_win_rate, 3)
            if (tot_place_rate is not None and tot_win_rate is not None)
            else None
        )

        h["win5_metrics"] = {
            "total_win_rate": tot_win_rate,
            "total_place_rate": tot_place_rate,
            "place_minus_win_gap": gap,
            "surface_win_rate": _safe_rate(surf[0], surf[2]) if surf else None,
            "venue_win_rate": _safe_rate(ven[0], ven[2]) if ven else None,
            "distance_win_rate": _safe_rate(dist[0], dist[2]) if dist else None,
            "market_win_share": None,
        }

        w_odds = h.get("win_odds")
        if isinstance(w_odds, (int, float)) and w_odds > 1.0:
            raw_probs.append((idx, 1.0 / float(w_odds)))

    market_entropy: float | None = None
    top1_share: float | None = None
    top3_share: float | None = None
    chaos_label = "未確認（オッズ発売前）"

    if raw_probs:
        total_raw = sum(p for _, p in raw_probs)
        shares: list[float] = []
        for idx, p in raw_probs:
            q = p / total_raw
            shares.append(q)
            if "win5_metrics" not in horses[idx]:
                horses[idx]["win5_metrics"] = {}
            horses[idx]["win5_metrics"]["market_win_share"] = round(q, 4)

        shares_sorted = sorted(shares, reverse=True)
        top1_share = round(shares_sorted[0], 3)
        top3_share = round(sum(shares_sorted[:3]), 3)
        market_entropy = round(-sum(s * math.log2(s) for s in shares_sorted if s > 0), 3)

        if top1_share >= 0.38:
            chaos_label = "堅め（1点突破候補）"
        elif top1_share >= 0.27:
            chaos_label = "標準（1〜2頭絞り候補）"
        elif top1_share >= 0.19:
            chaos_label = "やや混戦（2〜3頭推奨）"
        else:
            chaos_label = "大混戦（3〜5頭手広く推奨）"

    enriched = dict(bundle)
    enriched["win5_summary"] = {
        "has_live_odds": bool(raw_probs),
        "market_entropy": market_entropy,
        "top1_market_share": top1_share,
        "top3_market_share": top3_share,
        "chaos_label": chaos_label,
    }
    return enriched


def _fetch_all_legs_parallel(
    leg_infos: list[dict[str, Any]],
    race_date: str | None,
    include_odds: bool,
    include_earlier_races: bool,
    fetch_career: bool,
    workers: int = 8,
) -> list[dict[str, Any]]:
    """Fetch shutuba, JMA, odds, earlier-race bias, and careers for 5 legs in shared worker pools."""
    shutubas: dict[str, dict[str, Any]] = {}
    odds_by_race: dict[str, dict[int, dict[str, Any]]] = {}
    jma_cache: dict[str, dict[str, Any]] = {}
    jma_err_cache: dict[str, str] = {}
    earlier_by_prefix: dict[str, list[dict[str, Any]]] = {}
    career_by_id: dict[str, list[dict[str, Any]]] = {}
    career_errors: dict[str, str] = {}

    def _get_shutuba(rid: str) -> tuple[str, dict[str, Any]]:
        url = f"https://race.netkeiba.com/race/shutuba.html?race_id={rid}"
        _, ct, raw = fvs._http_get_bytes(url)
        enc = fvs._detect_encoding(raw, ct)
        return rid, frb.parse_shutuba_html(raw.decode(enc, errors="replace"), rid)

    # Phase A: Shutuba + Odds in parallel
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs_s = [pool.submit(_get_shutuba, l["race_id"]) for l in leg_infos]
        futs_o: dict[Any, str] = {}
        if include_odds:
            def _get_o1(rid: str) -> tuple[str, dict[int, dict[str, Any]]]:
                url = f"https://race.netkeiba.com/api/api_get_jra_odds.html?race_id={rid}&type=1&action=init&sort=odds"
                _, _, raw = fvs._http_get_bytes(url)
                return rid, {1: json.loads(raw.decode("utf-8", errors="replace"))}

            futs_o = {pool.submit(_get_o1, l["race_id"]): l["race_id"] for l in leg_infos}

        for fut in as_completed(futs_s):
            rid, sh = fut.result()
            shutubas[rid] = sh

        for fut in futs_o:
            try:
                rid, o_payload = fut.result()
                odds_by_race[rid] = o_payload
            except (HTTPError, URLError, json.JSONDecodeError, ValueError, OSError):
                pass

    # Determine unique venues, earlier-race URLs, and unique horses across all 5 legs
    unique_venues = sorted(
        {sh["venue"] for sh in shutubas.values() if sh.get("venue") and sh["venue"] != "未確認"}
    )

    earlier_requests: list[tuple[str, str]] = []
    if include_earlier_races:
        max_r_by_prefix: dict[str, int] = {}
        for l in leg_infos:
            rid = l["race_id"]
            prefix, rno = rid[:-2], int(rid[-2:])
            max_r_by_prefix[prefix] = max(max_r_by_prefix.get(prefix, 0), rno)
        for prefix, max_r in max_r_by_prefix.items():
            for r in range(1, max_r):
                earlier_requests.append((prefix, f"{prefix}{r:02d}"))

    unique_horse_urls: dict[str, str] = {}
    if fetch_career:
        for sh in shutubas.values():
            for e in sh["entries"]:
                unique_horse_urls.setdefault(e["horse_id"], e["career_url"])

    # Phase B: JMA + Earlier Races + All Horse Careers in ONE shared pool
    def _get_jma(venue: str) -> tuple[str, dict[str, Any] | None, str | None]:
        try:
            return venue, fvs.fetch_jma_venue(venue), None
        except (ValueError, HTTPError, URLError, json.JSONDecodeError, OSError) as exc:
            return venue, None, str(exc)

    def _get_earlier(item: tuple[str, str]) -> tuple[str, dict[str, Any] | None]:
        prefix, erid = item
        time.sleep(0.02)
        try:
            url = f"https://race.netkeiba.com/race/result.html?race_id={erid}"
            _, r_ct, r_raw = fvs._http_get_bytes(url)
            r_enc = fvs._detect_encoding(r_raw, r_ct)
            return prefix, frb.parse_result_summary_html(r_raw.decode(r_enc, errors="replace"), erid)
        except (HTTPError, URLError, ValueError, OSError):
            return prefix, None

    def _get_career(item: tuple[str, str]) -> tuple[str, list[dict[str, Any]] | None, str | None]:
        hid, url = item
        time.sleep(0.02)
        try:
            _, h_ct, h_raw = fvs._http_get_bytes(url)
            h_enc = fvs._detect_encoding(h_raw, h_ct)
            return hid, frb.parse_horse_career_html(h_raw.decode(h_enc, errors="replace")), None
        except (HTTPError, URLError, ValueError, OSError) as exc:
            return hid, None, str(exc)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        j_futs = [pool.submit(_get_jma, v) for v in unique_venues]
        e_futs = [pool.submit(_get_earlier, item) for item in earlier_requests]
        c_futs = [pool.submit(_get_career, item) for item in unique_horse_urls.items()]

        for fut in as_completed(j_futs):
            v, jdata, jerr = fut.result()
            if jdata is not None:
                jma_cache[v] = jdata
            if jerr is not None:
                jma_err_cache[v] = jerr

        for fut in as_completed(e_futs):
            prefix, res = fut.result()
            if res is not None:
                earlier_by_prefix.setdefault(prefix, []).append(res)

        for fut in as_completed(c_futs):
            hid, runs, err = fut.result()
            if err:
                career_errors[hid] = err
            elif runs is not None:
                career_by_id[hid] = runs

    # Phase C: Assemble each leg cleanly in WIN1..WIN5 order
    leg_bundles: list[dict[str, Any]] = []
    for leg_info in leg_infos:
        rid = leg_info["race_id"]
        sh = shutubas[rid]
        venue = sh["venue"]
        target_surface = sh["surface"]
        target_distance = sh["distance"]
        target_turn = sh["turn"]

        horses: list[dict[str, Any]] = []
        for e in sh["entries"]:
            hid = e["horse_id"]
            if fetch_career:
                stats = (
                    frb.aggregate_horse_stats(
                        career_by_id[hid],
                        target_surface=target_surface,
                        target_distance=target_distance,
                        target_venue=venue,
                        target_turn=target_turn,
                        race_date=race_date,
                        current_impost=e["impost"],
                    )
                    if hid in career_by_id
                    else {"error": career_errors.get(hid, "取得失敗")}
                )
            else:
                stats = {}
            horses.append({**e, "stats": stats})

        odds_summary = None
        if include_odds and rid in odds_by_race:
            odds_summary = frb._summarize_odds(odds_by_race[rid], sh["entries"])
            win_by_no = {w["horse_no"]: w for w in odds_summary["win_place_odds"]}
            for h in horses:
                w_info = win_by_no.get(h["horse_no"])
                if w_info:
                    h["win_odds"] = w_info["win_odds"]
                    h["popularity"] = w_info["popularity"]
                    h["place_odds_min"] = w_info["place_odds_min"]
                    h["place_odds_max"] = w_info["place_odds_max"]

        same_day_bias = None
        if include_earlier_races:
            prefix, target_r = rid[:-2], int(rid[-2:])
            pre_races = [r for r in earlier_by_prefix.get(prefix, []) if r["race_no"] < target_r]
            same_day_bias = frb.compute_same_day_bias(pre_races, target_surface)

        raw_bundle = {
            "win5_leg_no": leg_info["leg_no"],
            "win5_label": leg_info["label"],
            "race": {
                "race_id": rid,
                "race_name": sh["race_name"],
                "venue": venue,
                "surface": target_surface,
                "distance": target_distance,
                "turn": target_turn,
                "going": sh["going"],
                "post_time": sh["post_time"],
                "field_size": sh["field_size"],
                "race_data01": sh["race_data01"],
                "race_data02": sh["race_data02"],
                "source_url": sh["source_url"],
            },
            "weather_jma": jma_cache.get(venue),
            "weather_error": jma_err_cache.get(venue),
            "same_day_bias": same_day_bias,
            "odds_summary": odds_summary,
            "horses": horses,
        }
        leg_bundles.append(enrich_leg_for_win5(raw_bundle))

    return leg_bundles


def fetch_win5_bundle(
    date: str | None = None,
    idx: int = 0,
    race_ids: list[str] | None = None,
    include_odds: bool = True,
    include_earlier_races: bool = False,
    fetch_career: bool = True,
    summary_only: bool = False,
    workers: int = 8,
) -> dict[str, Any]:
    """Fetch WIN5 meta + all 5 race bundles concurrently with 1st-place metrics and chaos labels."""
    if race_ids:
        if len(race_ids) != 5:
            raise ValueError(f"--race-ids はちょうど5つの12桁 race_id を指定してください（現在: {len(race_ids)}個）。")
        win5_meta: dict[str, Any] = {
            "source_url": "manual://race-ids",
            "target_date": date or "未確認",
            "carryover_yen": 0,
            "total_votes": None,
            "total_sales_yen": None,
            "settled": False,
            "winning_horse_nos": [],
            "winning_popularities": [],
            "payout_yen": None,
            "winning_tickets": None,
            "remaining_tickets": [],
            "legs": [
                {
                    "leg_no": i + 1,
                    "race_id": rid,
                    "label": f"WIN{i + 1}",
                    "venue": frb.infer_race_context_from_id(rid)["venue"],
                    "race_no": frb.infer_race_context_from_id(rid)["race_no"],
                }
                for i, rid in enumerate(race_ids)
            ],
        }
    else:
        win5_meta = fetch_win5_page(date=date, idx=idx)
        if len(win5_meta["legs"]) != 5:
            raise ValueError(
                f"WIN5ページから5レースを特定できませんでした（検出数: {len(win5_meta['legs'])}件）。URL: {win5_meta['source_url']}"
            )

    if summary_only:
        return {"win5_meta": win5_meta, "legs": []}

    race_date_arg = win5_meta["target_date"] if win5_meta["target_date"] != "未確認" else None
    leg_bundles = _fetch_all_legs_parallel(
        win5_meta["legs"],
        race_date=race_date_arg,
        include_odds=include_odds,
        include_earlier_races=include_earlier_races,
        fetch_career=fetch_career,
        workers=workers,
    )
    return {"win5_meta": win5_meta, "legs": leg_bundles}


def format_win5_overview_markdown(data: dict[str, Any]) -> str:
    """Format WIN5 overview header and 5-race chaos comparison table."""
    meta = data["win5_meta"]
    legs = data.get("legs") or []

    lines = [
        f"# WIN5 決定論的データバンドル（対象日: `{meta['target_date']}`）",
        f"- **キャリーオーバー**: `{meta['carryover_yen']:,}円`",
        f"- **出典URL**: {meta['source_url']}",
    ]
    if meta.get("total_sales_yen") is not None:
        lines.append(
            f"- **発売規模**: `{meta['total_sales_yen']:,}円`（{meta['total_votes']:,}票）"
        )
    if meta.get("settled"):
        win_str = "-".join(str(x) for x in meta["winning_horse_nos"])
        lines.append(
            f"- **確定結果**: 的中馬番 `{win_str}` / 払戻 `{meta['payout_yen']:,}円`（的中 {meta['winning_tickets']}票）"
        )
    lines.append("")
    lines.append("## 対象5レース一覧＆混戦度サマリー")
    lines.append(
        "| 順 | race_id | 場/R | レース名 | 条件 | 頭数 | 1人気シェア | 上位3シェア | 混戦度判定 |"
    )
    lines.append("|---:|---|---|---|---|---:|---:|---:|---|")

    if not legs:
        for l_info in meta["legs"]:
            lines.append(
                f"| WIN{l_info['leg_no']} | `{l_info['race_id']}` | {l_info['venue']}{l_info['race_no']}R | {l_info['label']} | - | - | - | - | - |"
            )
    else:
        for b in legs:
            r = b["race"]
            ws = b.get("win5_summary") or {}
            t1 = f"{ws['top1_market_share'] * 100:.1f}%" if ws.get("top1_market_share") is not None else "未確認"
            t3 = f"{ws['top3_market_share'] * 100:.1f}%" if ws.get("top3_market_share") is not None else "未確認"
            cond = f"{r['surface']}{r['distance'] or '?'}m({r['turn']}/{r['going']})"
            lines.append(
                f"| WIN{b['win5_leg_no']} | `{r['race_id']}` | {r['venue']}{int(r['race_id'][-2:]):02d}R | {r['race_name']} | {cond} | {r['field_size']} | {t1} | {t3} | {ws.get('chaos_label', '未確認')} |"
            )
    return "\n".join(lines)


def format_single_leg_markdown(meta: dict[str, Any], b: dict[str, Any]) -> str:
    """Format a self-contained single-leg Markdown ledger with single-race parity depth."""
    r = b["race"]
    ws = b.get("win5_summary") or {}
    lines = [
        f"# WIN{b['win5_leg_no']} 個別確定データ: {r['venue']}{int(r['race_id'][-2:]):02d}R {r['race_name']} (`{r['race_id']}`)",
        f"- **WIN5対象日 / キャリーオーバー**: `{meta['target_date']}` / `{meta['carryover_yen']:,}円`",
        f"- **条件**: {r['venue']} / {r['surface']}{r['distance'] or '未確認'}m / {r['turn']}回り / 発走 {r['post_time']} / 発表馬場 `{r['going']}` / {r['field_size']}頭",
        f"- **詳細**: {r['race_data02']}",
        f"- **混戦度**: {ws.get('chaos_label', '未確認')}"
        + (f"（1人気シェア {ws['top1_market_share']*100:.1f}% / 上位3計 {ws['top3_market_share']*100:.1f}%）" if ws.get("top1_market_share") is not None else ""),
        f"- **一次出典**: {r['source_url']}",
        "",
    ]

    if b.get("weather_jma"):
        lines.append(fvs.format_jma_markdown(b["weather_jma"]))
        lines.append("")

    bias = b.get("same_day_bias")
    if bias and bias.get("sample_races"):
        lines.append(f"### 当日先行レースバイアス（{bias['target_surface']} {bias['sample_races']}R集計）")
        if bias.get("going_progression"):
            lines.append("- **馬場推移**: " + " / ".join(bias["going_progression"]))
        lines.append(
            f"- **3着内枠分布**: 内(1〜4枠) `{bias['top3_inner_post_count']}` vs 外(5〜8枠) `{bias['top3_outer_post_count']}` / 勝馬平均4角 `{bias['avg_winner_c4_pos']}`番手 / 連対4角4内率 `{(bias['top2_c4_within4_rate'] or 0)*100:.1f}%`"
        )
        lines.append("")

    lines.append("### 出走馬・単一レース同等＋1着定量指標一覧")
    lines.append(
        "| 枠 | 馬番 | 馬名 | 性齢 | 斤量 | 騎手 | 馬体重 | 単勝(人気) | 市場勝率 | 通算勝率 | 善戦差 | 脚質 | 開催場 | 同距離 | 同条件 | 回り | 道悪 | 平均着差(5) | 上り3F(5) | PCI(5) | ローテ |"
    )
    lines.append("|---:|---:|---|---|---:|---|---|---:|---:|---:|---:|---|---|---|---|---|---|---:|---:|---:|---|")
    for h in b["horses"]:
        st = h.get("stats") or {}
        wm = h.get("win5_metrics") or {}
        odds_s = f"{h['win_odds']:.1f}({h['popularity']}人)" if h.get("win_odds") is not None else "未確認"
        mkt_s = f"{wm['market_win_share']*100:.1f}%" if wm.get("market_win_share") is not None else "-"
        tot_wr = f"{wm['total_win_rate']*100:.1f}%" if wm.get("total_win_rate") is not None else "-"
        gap_s = f"{wm['place_minus_win_gap']*100:+.1f}%" if wm.get("place_minus_win_gap") is not None else "-"
        lines.append(
            "| {p} | {u} | {n} | {sa} | {imp} | {j} | {wt} | {o} | {m} | {wr} | {g} | {sty} | {ven} | {dst} | {vd} | {trn} | {bad} | {mg} | {l3} | {pci} | {rot} |".format(
                p=h["post_no"] if h["post_no"] is not None else "-",
                u=h["horse_no"] if h["horse_no"] is not None else "-",
                n=h["name"],
                sa=h["sex_age"],
                imp=h["impost"] if h["impost"] is not None else "-",
                j=h["jockey"],
                wt=h["weight_raw"],
                o=odds_s,
                m=mkt_s,
                wr=tot_wr,
                g=gap_s,
                sty=st.get("running_style", "-"),
                ven=st.get("venue_record", "-"),
                dst=st.get("distance_record", "-"),
                vd=st.get("venue_distance_record", "-"),
                trn=st.get("turn_record", "-"),
                bad=(st.get("going_records") or {}).get("道悪計", "-"),
                mg=f"{st['avg_margin_last5']:+.2f}" if st.get("avg_margin_last5") is not None else "-",
                l3=f"{st['avg_last3f_last5']:.2f}" if st.get("avg_last3f_last5") is not None else "-",
                pci=f"{st['avg_pci_last5']:.1f}" if st.get("avg_pci_last5") is not None else "-",
                rot=st.get("rotation_label", "-"),
            )
        )

    hidden = [
        f"- **{h['horse_no']}{h['name']}**: " + " / ".join(h["stats"]["hidden_form_flags"])
        for h in b["horses"]
        if (h.get("stats") or {}).get("hidden_form_flags")
    ]
    if hidden:
        lines.append("")
        lines.append("### 近走「隠れ好走」自動検知フラグ")
        lines.extend(hidden)
    return "\n".join(lines)


def write_split_bundle(data: dict[str, Any], split_dir: Path) -> dict[str, str]:
    """Write overview.md, leg_1.md..leg_5.md, and bundle.json into split_dir."""
    split_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}

    ov_path = split_dir / "overview.md"
    ov_path.write_text(format_win5_overview_markdown(data), encoding="utf-8")
    paths["overview"] = str(ov_path)

    for b in data.get("legs") or []:
        leg_no = b["win5_leg_no"]
        p = split_dir / f"leg_{leg_no}.md"
        p.write_text(format_single_leg_markdown(data["win5_meta"], b), encoding="utf-8")
        paths[f"leg_{leg_no}"] = str(p)

    json_path = split_dir / "bundle.json"
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    paths["bundle_json"] = str(json_path)
    return paths


def format_win5_bundle_markdown(data: dict[str, Any]) -> str:
    """Format WIN5 metadata, 5-race chaos summary, JMA forecasts, and per-leg tables."""
    legs = data.get("legs") or []
    overview = format_win5_overview_markdown(data)
    if not legs:
        return overview

    lines = [overview, "", "## 開催競馬場 気象庁公式予報"]
    seen_weather_venues: set[str] = set()
    for b in legs:
        v = b["race"]["venue"]
        if v in seen_weather_venues:
            continue
        seen_weather_venues.add(v)
        if b.get("weather_jma"):
            lines.append(fvs.format_jma_markdown(b["weather_jma"]))
            lines.append("")

    for b in legs:
        lines.append("---")
        lines.append(format_single_leg_markdown(data["win5_meta"], b))
        lines.append("")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    _configure_utf8()
    parser = argparse.ArgumentParser(
        description="WIN5 対象5レース一括取得・1着勝率集計・混戦度分析ツール"
    )
    src = parser.add_mutually_exclusive_group()
    src.add_argument("--date", help="対象開催日 (YYYYMMDD または YYYY-MM-DD)")
    src.add_argument("--idx", type=int, default=0, help="直近開催インデックス (0=直近開催, 1=次開催)")
    src.add_argument("--race-ids", help="カンマ区切りの5つの12桁race_id (WIN1..WIN5順)")

    parser.add_argument("--no-odds", action="store_true", help="公式単勝オッズ取得をスキップ")
    parser.add_argument("--include-earlier-races", action="store_true", help="当日先行レースバイアスを取得")
    parser.add_argument("--no-career", action="store_true", help="各馬DB過去戦績取得をスキップ（軽量モード）")
    parser.add_argument("--summary-only", action="store_true", help="WIN5ページ概要と5レースIDのみ高速取得")
    parser.add_argument("--workers", type=int, default=8, help="並列取得ワーカー数 (デフォルト: 8)")
    parser.add_argument("--split-dir", help="overview.md と leg_1.md..leg_5.md を個別出力するディレクトリ")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    parser.add_argument("--output", help="出力保存先ファイルパス")

    args = parser.parse_args(argv)
    try:
        rids = [x.strip() for x in args.race_ids.split(",") if x.strip()] if args.race_ids else None
        data = fetch_win5_bundle(
            date=args.date,
            idx=args.idx,
            race_ids=rids,
            include_odds=not args.no_odds,
            include_earlier_races=args.include_earlier_races,
            fetch_career=not args.no_career,
            summary_only=args.summary_only,
            workers=max(1, min(16, args.workers)),
        )
        split_paths = write_split_bundle(data, Path(args.split_dir)) if args.split_dir else None
        if args.format == "markdown":
            out_txt = format_win5_bundle_markdown(data)
            if split_paths:
                out_txt += "\n\n## 分離台帳出力ファイル\n" + "\n".join(
                    f"- `{k}`: `{v}`" for k, v in split_paths.items()
                )
        else:
            out_obj = dict(data)
            if split_paths:
                out_obj["split_files"] = split_paths
            out_txt = json.dumps(out_obj, ensure_ascii=False, indent=2)

        if args.output:
            p = Path(args.output)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(out_txt, encoding="utf-8")
        print(out_txt)
        return 0
    except (ValueError, HTTPError, URLError, json.JSONDecodeError, OSError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
