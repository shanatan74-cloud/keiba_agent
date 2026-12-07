#!/usr/bin/env python3
"""Prediction history logger, official netkeiba result settler, and ROI/PDCA evaluator."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import importlib.util
import itertools
import json
from pathlib import Path
import re
import sys
from typing import Any
from urllib.error import HTTPError, URLError
import uuid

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

try:
    import fetch_win5_bundle as fwb  # type: ignore[no-redef]
except ImportError:
    fwb = _load_sibling("fetch_win5_bundle")


PAYOUT_CLASS_MAP: dict[str, str] = {
    "Tansho": "単勝",
    "Fukusho": "複勝",
    "Wakuren": "枠連",
    "Umaren": "馬連",
    "Wide": "ワイド",
    "Umatan": "馬単",
    "Fuku3": "3連複",
    "Tan3": "3連単",
}

BET_TYPE_ALIASES: dict[str, str] = {
    "三連複": "3連複",
    "三連単": "3連単",
}

UNORDERED_BET_TYPES = frozenset({"枠連", "馬連", "ワイド", "3連複"})


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except OSError:
                pass


def _default_history_path() -> Path:
    # <repo>/.agents/plugins/keiba-predictor/skills/keiba-prediction/scripts/evaluate_results.py -> parents[6] is workspace root
    resolved = Path(__file__).resolve()
    for parent in resolved.parents:
        if (parent / ".agents").is_dir():
            return parent / "history" / "predictions.jsonl"
    return Path.cwd() / "history" / "predictions.jsonl"


def _default_win5_history_path() -> Path:
    resolved = Path(__file__).resolve()
    for parent in resolved.parents:
        if (parent / ".agents").is_dir():
            return parent / "history" / "win5_predictions.jsonl"
    return Path.cwd() / "history" / "win5_predictions.jsonl"


def _strip_tags(fragment: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", fragment)
    return " ".join(txt.replace("&nbsp;", " ").split())


def parse_race_result_html(html: str, race_id: str) -> dict[str, Any]:
    """Parse netkeiba race result.html into full finishers list and all 8 official payouts."""
    summary = frb.parse_result_summary_html(html, race_id)

    # Full finishers from RaceTable01
    parser = frb._SimpleTableParser("RaceTable01")
    parser.feed(html)
    parser.close()
    finishers: list[dict[str, Any]] = []
    if len(parser.rows) > 1:
        for row in parser.rows[1:]:
            if len(row) < 13:
                continue
            rk = frb._safe_int(row[0]["text"])
            post_no = frb._safe_int(row[1]["text"])
            horse_no = frb._safe_int(row[2]["text"])
            name = row[3]["text"]
            pop = frb._safe_int(row[9]["text"])
            odds = frb._safe_float(row[10]["text"])
            if rk is not None and horse_no is not None:
                finishers.append(
                    {
                        "rank": rk,
                        "post_no": post_no,
                        "horse_no": horse_no,
                        "name": name,
                        "popularity": pop,
                        "odds": odds,
                    }
                )
    finishers.sort(key=lambda f: f["rank"])

    payouts: dict[str, list[dict[str, Any]]] = {jp: [] for jp in PAYOUT_CLASS_MAP.values()}
    for cls, jp_name in PAYOUT_CLASS_MAP.items():
        m_tr = re.search(rf'<tr[^>]*class="[^"]*\b{cls}\b[^"]*"[^>]*>(.*?)</tr>', html, re.S)
        if not m_tr:
            continue
        tr_html = m_tr.group(1)

        m_res = re.search(r'<td[^>]*class="[^"]*Result[^"]*"[^>]*>(.*?)</td>', tr_html, re.S)
        m_pay = re.search(r'<td[^>]*class="[^"]*Payout[^"]*"[^>]*>(.*?)</td>', tr_html, re.S)
        m_nin = re.search(r'<td[^>]*class="[^"]*Ninki[^"]*"[^>]*>(.*?)</td>', tr_html, re.S)
        if not m_res or not m_pay:
            continue

        res_td = m_res.group(1)
        combos: list[list[int]] = []
        uls = re.findall(r"<ul[^>]*>(.*?)</ul>", res_td, re.S)
        if uls:
            for ul in uls:
                nums = [int(n) for n in re.findall(r"\d+", _strip_tags(ul))]
                if nums:
                    combos.append(nums)
        else:
            spans = re.findall(r"<span[^>]*>\s*(\d+)\s*</span>", res_td)
            for s in spans:
                combos.append([int(s)])

        pay_td = m_pay.group(1)
        pay_values = [
            int(p.replace(",", "").replace("円", ""))
            for p in re.findall(r"[\d,]+円", _strip_tags(pay_td.replace("<br", " <br")))
        ]

        pop_values: list[int | None] = []
        if m_nin:
            pop_values = [
                int(p) for p in re.findall(r"(\d+)\s*人気", _strip_tags(m_nin.group(1)))
            ]

        for idx, (combo, yen) in enumerate(zip(combos, pay_values)):
            pop = pop_values[idx] if idx < len(pop_values) else None
            payouts[jp_name].append(
                {
                    "horses": combo,
                    "payout": yen,
                    "popularity": pop,
                }
            )

    return {
        "race_id": race_id,
        "race_name": summary["race_name"],
        "surface": summary["surface"],
        "distance": summary["distance"],
        "going": summary["going"],
        "settled": any(bool(v) for v in payouts.values()) or len(finishers) > 0,
        "finishers": finishers,
        "top3_horse_nos": [f["horse_no"] for f in finishers if f["rank"] <= 3],
        "winner_horse_no": finishers[0]["horse_no"] if finishers else None,
        "payouts": payouts,
    }


def fetch_race_result(race_id: str) -> dict[str, Any]:
    """Fetch and parse official netkeiba result.html for race_id."""
    url = f"https://race.netkeiba.com/race/result.html?race_id={race_id}"
    _, ct, raw = fvs._http_get_bytes(url)
    enc = fvs._detect_encoding(raw, ct)
    html = raw.decode(enc, errors="replace")
    parsed = parse_race_result_html(html, race_id)
    parsed["source_url"] = url
    return parsed


def settle_ticket(ticket: dict[str, Any], payouts: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Deterministically settle a single betting ticket against official JRA payouts."""
    raw_type = str(ticket.get("type", "")).strip()
    bet_type = BET_TYPE_ALIASES.get(raw_type, raw_type)
    selection = str(ticket.get("selection", "")).strip()
    stake = int(ticket.get("stake", 0))
    nums = [int(n) for n in re.findall(r"\d+", selection)]

    expected_key = tuple(sorted(nums)) if bet_type in UNORDERED_BET_TYPES else tuple(nums)
    hit = False
    payout_per_100 = 0

    for entry in payouts.get(bet_type, []):
        official_nums = entry["horses"]
        official_key = (
            tuple(sorted(official_nums)) if bet_type in UNORDERED_BET_TYPES else tuple(official_nums)
        )
        if expected_key and expected_key == official_key:
            hit = True
            payout_per_100 += int(entry["payout"])

    actual_return = int(payout_per_100 * (stake // 100)) if hit and stake >= 100 else 0
    return {
        "type": bet_type,
        "selection": selection,
        "stake": stake,
        "hit": hit,
        "payout_per_100": payout_per_100,
        "actual_return": actual_return,
        "net_profit": actual_return - stake,
    }


def _extract_marked_horses(marks: dict[str, Any]) -> dict[str, list[int]]:
    parsed: dict[str, list[int]] = {}
    for sym, val in (marks or {}).items():
        if isinstance(val, int) and not isinstance(val, bool):
            parsed[sym] = [val]
        elif isinstance(val, list):
            parsed[sym] = [int(x) for x in val if isinstance(x, int) and not isinstance(x, bool)]
        elif isinstance(val, str):
            parsed[sym] = [int(x) for x in re.findall(r"\d+", val)]
    return parsed


def evaluate_prediction_record(record: dict[str, Any], race_result: dict[str, Any]) -> dict[str, Any]:
    """Settle all tickets, mark accuracy, and win-probability Brier score for a prediction."""
    payouts = race_result.get("payouts", {})
    settled_tickets = [settle_ticket(t, payouts) for t in record.get("tickets", [])]
    total_stake = sum(t["stake"] for t in settled_tickets)
    total_return = sum(t["actual_return"] for t in settled_tickets)
    net_profit = total_return - total_stake
    roi_pct = round((total_return / total_stake) * 100.0, 1) if total_stake > 0 else 0.0
    any_hit = any(t["hit"] for t in settled_tickets)

    rank_by_horse = {
        f["horse_no"]: f["rank"] for f in race_result.get("finishers", []) if f.get("horse_no") is not None
    }
    winner = race_result.get("winner_horse_no")
    top3 = set(race_result.get("top3_horse_nos", []))

    mark_outcomes: dict[str, dict[str, int]] = {}
    for sym, horses in _extract_marked_horses(record.get("marks", {})).items():
        if not horses:
            continue
        wins = sum(1 for h in horses if h == winner)
        top2 = sum(1 for h in horses if rank_by_horse.get(h, 99) <= 2)
        places = sum(1 for h in horses if h in top3)
        mark_outcomes[sym] = {"count": len(horses), "win": wins, "top2": top2, "top3": places}

    # Brier score on estimated win probabilities (1 if horse won else 0)
    est_probs = record.get("est_probs") or {}
    brier_terms: list[float] = []
    if isinstance(est_probs, dict) and winner is not None:
        for h_key, p_val in est_probs.items():
            try:
                h_no = int(str(h_key))
                p = float(p_val)
                y = 1.0 if h_no == winner else 0.0
                brier_terms.append((p - y) ** 2)
            except (TypeError, ValueError):
                continue
    brier_score = round(sum(brier_terms) / len(brier_terms), 4) if brier_terms else None

    return {
        "prediction_id": record.get("prediction_id"),
        "race_id": record.get("race_id"),
        "race_name": record.get("race_name") or race_result.get("race_name"),
        "race_date": record.get("race_date", ""),
        "venue": record.get("venue", ""),
        "going": race_result.get("going") if race_result.get("going") != "未確認" else record.get("going", "未確認"),
        "settled_at": datetime.now(timezone.utc).isoformat(),
        "top3_horse_nos": race_result.get("top3_horse_nos", []),
        "winner_horse_no": winner,
        "total_stake": total_stake,
        "total_return": total_return,
        "net_profit": net_profit,
        "roi_pct": roi_pct,
        "any_hit": any_hit,
        "tickets": settled_tickets,
        "mark_outcomes": mark_outcomes,
        "brier_score": brier_score,
    }


def load_history(history_path: Path) -> list[dict[str, Any]]:
    if not history_path.is_file():
        return []
    records: list[dict[str, Any]] = []
    for line in history_path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s:
            records.append(json.loads(s))
    return records


def save_history(history_path: Path, records: list[dict[str, Any]]) -> None:
    history_path.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(json.dumps(r, ensure_ascii=False) for r in records)
    if content:
        content += "\n"
    history_path.write_text(content, encoding="utf-8")


def record_prediction(
    record: dict[str, Any], history_path: Path, overwrite: bool = False
) -> dict[str, Any]:
    """Append or update a prediction record in history JSONL."""
    race_id = str(record.get("race_id", "")).strip()
    if not race_id:
        raise ValueError("record には race_id が必要です。")
    entry = dict(record)
    entry.setdefault("prediction_id", uuid.uuid4().hex[:12])
    entry.setdefault("recorded_at", datetime.now(timezone.utc).isoformat())

    existing = load_history(history_path)
    if overwrite:
        existing = [r for r in existing if str(r.get("race_id")) != race_id]
    existing.append(entry)
    save_history(history_path, existing)
    return entry


def summarize_history(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute cumulative ROI, hit rates, per-bet-type ROI, per-mark rates, and Brier score."""
    settled_recs = [r for r in records if isinstance(r.get("settlement"), dict)]
    total_races = len(records)
    settled_races = len(settled_recs)

    total_stake = 0
    total_return = 0
    hit_races = 0
    by_bet_type: dict[str, dict[str, int]] = {}
    by_going: dict[str, dict[str, int]] = {}
    by_mark: dict[str, dict[str, int]] = {}
    brier_scores: list[float] = []

    for rec in settled_recs:
        s = rec["settlement"]
        stake = int(s.get("total_stake", 0))
        ret = int(s.get("total_return", 0))
        total_stake += stake
        total_return += ret
        if s.get("any_hit"):
            hit_races += 1

        going = s.get("going") or rec.get("going") or "未確認"
        g_agg = by_going.setdefault(going, {"races": 0, "hits": 0, "stake": 0, "return": 0})
        g_agg["races"] += 1
        g_agg["hits"] += 1 if s.get("any_hit") else 0
        g_agg["stake"] += stake
        g_agg["return"] += ret

        for t in s.get("tickets", []):
            bt = t["type"]
            b_agg = by_bet_type.setdefault(bt, {"count": 0, "hits": 0, "stake": 0, "return": 0})
            b_agg["count"] += 1
            b_agg["hits"] += 1 if t["hit"] else 0
            b_agg["stake"] += int(t["stake"])
            b_agg["return"] += int(t["actual_return"])

        for sym, mo in (s.get("mark_outcomes") or {}).items():
            m_agg = by_mark.setdefault(sym, {"count": 0, "win": 0, "top2": 0, "top3": 0})
            m_agg["count"] += mo["count"]
            m_agg["win"] += mo["win"]
            m_agg["top2"] += mo["top2"]
            m_agg["top3"] += mo["top3"]

        if s.get("brier_score") is not None:
            brier_scores.append(float(s["brier_score"]))

    def _add_roi(d: dict[str, int]) -> dict[str, Any]:
        out = dict(d)
        out["roi_pct"] = round((d["return"] / d["stake"]) * 100.0, 1) if d["stake"] > 0 else 0.0
        return out

    return {
        "total_recorded_races": total_races,
        "settled_races": settled_races,
        "pending_races": total_races - settled_races,
        "hit_races": hit_races,
        "race_hit_rate_pct": round((hit_races / settled_races) * 100.0, 1) if settled_races > 0 else 0.0,
        "total_stake": total_stake,
        "total_return": total_return,
        "net_profit": total_return - total_stake,
        "cumulative_roi_pct": round((total_return / total_stake) * 100.0, 1) if total_stake > 0 else 0.0,
        "avg_brier_score": round(sum(brier_scores) / len(brier_scores), 4) if brier_scores else None,
        "by_bet_type": {k: _add_roi(v) for k, v in by_bet_type.items()},
        "by_going": {k: _add_roi(v) for k, v in by_going.items()},
        "by_mark": by_mark,
    }


def format_settlement_markdown(s: dict[str, Any]) -> str:
    sign = "+" if s["net_profit"] >= 0 else ""
    lines = [
        f"### レース結果精算: {s['race_name']} (`{s['race_id']}`)",
        f"- **馬場**: `{s['going']}` / **確定3着以内馬番**: `{s['top3_horse_nos']}`",
        f"- **投資合計 / 払戻合計**: `{s['total_stake']:,}円` / `{s['total_return']:,}円`（収支 `{sign}{s['net_profit']:,}円` / 回収率 `{s['roi_pct']:.1f}%`）",
        "",
        "| 券種 | 買い目 | 投資額 | 結果 | 100円配当 | 払戻額 | 純損益 |",
        "|---|---|---:|:---:|---:|---:|---:|",
    ]
    for t in s["tickets"]:
        t_sign = "+" if t["net_profit"] >= 0 else ""
        res_lbl = "的中" if t["hit"] else "不的中"
        lines.append(
            f"| {t['type']} | {t['selection']} | {t['stake']:,}円 | {res_lbl} | {t['payout_per_100']:,}円 | {t['actual_return']:,}円 | {t_sign}{t['net_profit']:,}円 |"
        )
    if s.get("brier_score") is not None:
        lines.append("")
        lines.append(f"- **確率予測キャリブレーション (Brier Score)**: `{s['brier_score']:.4f}`（小さいほど高精度）")
    return "\n".join(lines)


def _normalize_win5_date(raw_date: str) -> str:
    digits = re.sub(r"[^0-9]", "", str(raw_date or ""))
    if len(digits) == 8:
        return f"{digits[0:4]}-{digits[4:6]}-{digits[6:8]}"
    return str(raw_date or "").strip()


def record_win5_prediction(
    record: dict[str, Any], history_path: Path, overwrite: bool = False
) -> dict[str, Any]:
    """Append or replace a WIN5 prediction record in win5_predictions.jsonl."""
    t_date = _normalize_win5_date(str(record.get("target_date", "")))
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", t_date):
        raise ValueError("WIN5 record には YYYY-MM-DD または YYYYMMDD の target_date が必要です。")

    entry = dict(record)
    entry["target_date"] = t_date
    entry.setdefault("prediction_id", uuid.uuid4().hex[:12])
    entry.setdefault("recorded_at", datetime.now(timezone.utc).isoformat())

    existing = load_history(history_path)
    if overwrite:
        existing = [r for r in existing if _normalize_win5_date(str(r.get("target_date", ""))) != t_date]
    existing.append(entry)
    save_history(history_path, existing)
    return entry


def _extract_win5_leg_picks(record: dict[str, Any]) -> list[set[int]]:
    """Return 5 sets of selected horse_no per leg (union across formations or legs)."""
    picks_by_leg: list[set[int]] = [set() for _ in range(5)]
    formations = record.get("formations")
    if isinstance(formations, list) and formations:
        for f in formations:
            lp = f.get("leg_picks")
            if isinstance(lp, list) and len(lp) == 5:
                for k in range(5):
                    for h in lp[k]:
                        picks_by_leg[k].add(int(h))
        return picks_by_leg

    legs = record.get("legs")
    if isinstance(legs, list) and len(legs) == 5:
        for k, leg in enumerate(legs):
            for h in leg.get("selected_horses") or []:
                picks_by_leg[k].add(int(h))
    return picks_by_leg


def _check_win5_combo_hit(record: dict[str, Any], winners: list[int]) -> bool:
    """Verify whether the exact 5-horse winning tuple is covered by recorded formations/legs."""
    if len(winners) != 5:
        return False
    w_tuple = tuple(int(x) for x in winners)
    formations = record.get("formations")
    if isinstance(formations, list) and formations:
        for f in formations:
            lp = f.get("leg_picks")
            if isinstance(lp, list) and len(lp) == 5:
                if all(w_tuple[k] in {int(x) for x in lp[k]} for k in range(5)):
                    return True
        return False

    legs = record.get("legs")
    if isinstance(legs, list) and len(legs) == 5:
        return all(w_tuple[k] in {int(x) for x in (legs[k].get("selected_horses") or [])} for k in range(5))
    return False


def evaluate_win5_record(record: dict[str, Any], win5_result: dict[str, Any]) -> dict[str, Any]:
    """Settle a WIN5 prediction record against official netkeiba WIN5 outcome & payout."""
    winners = [int(x) for x in (win5_result.get("winning_horse_nos") or [])]
    if len(winners) != 5:
        raise ValueError("公式WIN5確定勝ち馬（5頭）が取得できていません。")

    leg_sets = _extract_win5_leg_picks(record)
    leg_hits = [winners[k] in leg_sets[k] for k in range(5)]
    legs_hit_count = sum(1 for h in leg_hits if h)
    win5_hit = _check_win5_combo_hit(record, winners)

    # Calculate unique total stake if not explicitly given
    total_stake = record.get("total_stake")
    if not isinstance(total_stake, int) or total_stake <= 0:
        unique_set: set[tuple[int, ...]] = set()
        formations = record.get("formations")
        if isinstance(formations, list) and formations:
            for f in formations:
                lp = f.get("leg_picks")
                if isinstance(lp, list) and len(lp) == 5:
                    for combo in itertools.product(*([int(x) for x in lst] for lst in lp)):
                        unique_set.add(combo)
            total_stake = len(unique_set) * 100
        else:
            cnt = 1
            for s in leg_sets:
                cnt *= max(1, len(s))
            total_stake = cnt * 100

    payout_yen = int(win5_result.get("payout_yen") or 0)
    actual_return = payout_yen if win5_hit else 0
    net_profit = actual_return - total_stake
    roi_pct = round((actual_return / total_stake) * 100.0, 1) if total_stake > 0 else 0.0

    # Win-probability Brier score across all 5 legs where est_win_probs exist
    brier_terms: list[float] = []
    for k, leg in enumerate(record.get("legs") or []):
        if k >= 5:
            break
        est_probs = leg.get("est_win_probs") or {}
        if isinstance(est_probs, dict):
            for h_key, p_val in est_probs.items():
                try:
                    h_no = int(str(h_key))
                    p = float(p_val)
                    y = 1.0 if h_no == winners[k] else 0.0
                    brier_terms.append((p - y) ** 2)
                except (TypeError, ValueError):
                    continue
    brier_score = round(sum(brier_terms) / len(brier_terms), 4) if brier_terms else None

    return {
        "prediction_id": record.get("prediction_id"),
        "target_date": _normalize_win5_date(str(record.get("target_date") or win5_result.get("target_date", ""))),
        "settled_at": datetime.now(timezone.utc).isoformat(),
        "winning_horse_nos": winners,
        "winning_popularities": win5_result.get("winning_popularities", []),
        "official_payout_yen": payout_yen,
        "leg_hits": leg_hits,
        "legs_hit_count": legs_hit_count,
        "win5_hit": win5_hit,
        "total_stake": total_stake,
        "actual_return": actual_return,
        "net_profit": net_profit,
        "roi_pct": roi_pct,
        "brier_score": brier_score,
    }


def summarize_win5_history(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize cumulative WIN5 ROI, 5/5 hit rate, 4/5 near-miss count, and per-leg accuracy."""
    settled_recs = [r for r in records if isinstance(r.get("settlement"), dict)]
    total_events = len(records)
    settled_events = len(settled_recs)

    total_stake = 0
    total_return = 0
    win5_hits = 0
    near_miss_4 = 0
    leg_hit_counts = [0, 0, 0, 0, 0]
    briers: list[float] = []

    for rec in settled_recs:
        s = rec["settlement"]
        total_stake += int(s.get("total_stake", 0))
        total_return += int(s.get("actual_return", 0))
        if s.get("win5_hit"):
            win5_hits += 1
        elif s.get("legs_hit_count") == 4:
            near_miss_4 += 1
        for k, h in enumerate(s.get("leg_hits") or []):
            if k < 5 and h:
                leg_hit_counts[k] += 1
        if s.get("brier_score") is not None:
            briers.append(float(s["brier_score"]))

    per_leg_accuracy = [
        round((c / settled_events) * 100.0, 1) if settled_events > 0 else 0.0
        for c in leg_hit_counts
    ]
    return {
        "total_recorded_events": total_events,
        "settled_events": settled_events,
        "pending_events": total_events - settled_events,
        "win5_hits": win5_hits,
        "near_miss_4_of_5": near_miss_4,
        "win5_hit_rate_pct": round((win5_hits / settled_events) * 100.0, 1) if settled_events > 0 else 0.0,
        "total_stake": total_stake,
        "total_return": total_return,
        "net_profit": total_return - total_stake,
        "cumulative_roi_pct": round((total_return / total_stake) * 100.0, 1) if total_stake > 0 else 0.0,
        "per_leg_hit_rate_pct": {f"WIN{k+1}": per_leg_accuracy[k] for k in range(5)},
        "avg_brier_score": round(sum(briers) / len(briers), 4) if briers else None,
    }


def format_win5_settlement_markdown(s: dict[str, Any]) -> str:
    sign = "+" if s["net_profit"] >= 0 else ""
    win_str = "-".join(str(x) for x in s["winning_horse_nos"])
    leg_marks = " / ".join(
        f"WIN{k+1}:{'○' if h else '×'}" for k, h in enumerate(s["leg_hits"])
    )
    status = "WIN5的中！" if s["win5_hit"] else f"不的中（{s['legs_hit_count']}/5的中）"
    lines = [
        f"### WIN5 結果精算（`{s['target_date']}`）: **{status}**",
        f"- **確定勝ち馬**: `{win_str}` / **公式払戻**: `{s['official_payout_yen']:,}円`",
        f"- **レース別的中**: {leg_marks}",
        f"- **投資合計 / 払戻合計**: `{s['total_stake']:,}円` / `{s['actual_return']:,}円`（収支 `{sign}{s['net_profit']:,}円` / 回収率 `{s['roi_pct']:.1f}%`）",
    ]
    if s.get("brier_score") is not None:
        lines.append(f"- **確率キャリブレーション (Brier Score)**: `{s['brier_score']:.4f}`")
    return "\n".join(lines)


def format_win5_summary_markdown(summary: dict[str, Any]) -> str:
    sign = "+" if summary["net_profit"] >= 0 else ""
    lines = [
        "### WIN5 通算パフォーマンス＆回収率サマリー",
        f"- **記録回数 / 確定済 / 未確定**: {summary['total_recorded_events']}回 / {summary['settled_events']}回 / {summary['pending_events']}回",
        f"- **5/5的中回数 / 4/5惜敗**: {summary['win5_hits']}回（{summary['win5_hit_rate_pct']:.1f}%） / {summary['near_miss_4_of_5']}回",
        f"- **通算投資 / 通算払戻**: {summary['total_stake']:,}円 / {summary['total_return']:,}円（純損益 `{sign}{summary['net_profit']:,}円` / **回収率 `{summary['cumulative_roi_pct']:.1f}%`**）",
        "- **対象順別 突破率**: "
        + " / ".join(f"{k}: `{v:.1f}%`" for k, v in summary["per_leg_hit_rate_pct"].items()),
    ]
    if summary.get("avg_brier_score") is not None:
        lines.append(f"- **平均 Brier Score**: `{summary['avg_brier_score']:.4f}`")
    return "\n".join(lines)


def format_summary_markdown(summary: dict[str, Any]) -> str:
    sign = "+" if summary["net_profit"] >= 0 else ""
    lines = [
        "### 通算予想パフォーマンス＆回収率サマリー",
        f"- **記録レース / 確定済 / 未確定**: {summary['total_recorded_races']}R / {summary['settled_races']}R / {summary['pending_races']}R",
        f"- **的中レース数（的中率）**: {summary['hit_races']}R（{summary['race_hit_rate_pct']:.1f}%）",
        f"- **通算投資 / 通算払戻**: {summary['total_stake']:,}円 / {summary['total_return']:,}円（純損益 `{sign}{summary['net_profit']:,}円` / **回収率 `{summary['cumulative_roi_pct']:.1f}%`**）",
    ]
    if summary.get("avg_brier_score") is not None:
        lines.append(f"- **平均 Brier Score**: `{summary['avg_brier_score']:.4f}`")

    if summary["by_bet_type"]:
        lines.append("")
        lines.append("#### 券種別成績")
        lines.append("| 券種 | 点数 | 的中 | 投資額 | 払戻額 | 回収率 |")
        lines.append("|---|---:|---:|---:|---:|---:|")
        for bt, st in summary["by_bet_type"].items():
            lines.append(
                f"| {bt} | {st['count']} | {st['hits']} | {st['stake']:,}円 | {st['return']:,}円 | {st['roi_pct']:.1f}% |"
            )

    if summary["by_mark"]:
        lines.append("")
        lines.append("#### 印別精度")
        lines.append("| 印 | 対象頭数 | 勝率 | 連対率 | 複勝率 |")
        lines.append("|---|---:|---:|---:|---:|")
        for sym, m in summary["by_mark"].items():
            c = max(1, m["count"])
            lines.append(
                f"| {sym} | {m['count']} | {m['win']/c*100:.1f}% | {m['top2']/c*100:.1f}% | {m['top3']/c*100:.1f}% |"
            )
    return "\n".join(lines)


def _normalize_win5_date(raw_date: str) -> str:
    digits = re.sub(r"[^0-9]", "", str(raw_date or ""))
    if len(digits) == 8:
        return f"{digits[0:4]}-{digits[4:6]}-{digits[6:8]}"
    return str(raw_date or "").strip()


def record_win5_prediction(
    record: dict[str, Any], history_path: Path, overwrite: bool = False
) -> dict[str, Any]:
    """Append or replace a WIN5 prediction record in win5_predictions.jsonl."""
    t_date = _normalize_win5_date(str(record.get("target_date", "")))
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", t_date):
        raise ValueError("WIN5 record には YYYY-MM-DD または YYYYMMDD の target_date が必要です。")

    entry = dict(record)
    entry["target_date"] = t_date
    entry.setdefault("prediction_id", uuid.uuid4().hex[:12])
    entry.setdefault("recorded_at", datetime.now(timezone.utc).isoformat())

    existing = load_history(history_path)
    if overwrite:
        existing = [r for r in existing if _normalize_win5_date(str(r.get("target_date", ""))) != t_date]
    existing.append(entry)
    save_history(history_path, existing)
    return entry


def _extract_win5_leg_picks(record: dict[str, Any]) -> list[set[int]]:
    """Return 5 sets of selected horse_no per leg (union across formations or legs)."""
    picks_by_leg: list[set[int]] = [set() for _ in range(5)]
    formations = record.get("formations")
    if isinstance(formations, list) and formations:
        for f in formations:
            lp = f.get("leg_picks")
            if isinstance(lp, list) and len(lp) == 5:
                for k in range(5):
                    for h in lp[k]:
                        picks_by_leg[k].add(int(h))
        return picks_by_leg

    legs = record.get("legs")
    if isinstance(legs, list) and len(legs) == 5:
        for k, leg in enumerate(legs):
            for h in leg.get("selected_horses") or []:
                picks_by_leg[k].add(int(h))
    return picks_by_leg


def _check_win5_combo_hit(record: dict[str, Any], winners: list[int]) -> bool:
    """Verify whether the exact 5-horse winning tuple is covered by recorded formations/legs."""
    if len(winners) != 5:
        return False
    w_tuple = tuple(int(x) for x in winners)
    formations = record.get("formations")
    if isinstance(formations, list) and formations:
        for f in formations:
            lp = f.get("leg_picks")
            if isinstance(lp, list) and len(lp) == 5:
                if all(w_tuple[k] in {int(x) for x in lp[k]} for k in range(5)):
                    return True
        return False

    legs = record.get("legs")
    if isinstance(legs, list) and len(legs) == 5:
        return all(w_tuple[k] in {int(x) for x in (legs[k].get("selected_horses") or [])} for k in range(5))
    return False


def evaluate_win5_record(record: dict[str, Any], win5_result: dict[str, Any]) -> dict[str, Any]:
    """Settle a WIN5 prediction record against official netkeiba WIN5 outcome & payout."""
    winners = [int(x) for x in (win5_result.get("winning_horse_nos") or [])]
    if len(winners) != 5:
        raise ValueError("公式WIN5確定勝ち馬（5頭）が取得できていません。")

    leg_sets = _extract_win5_leg_picks(record)
    leg_hits = [winners[k] in leg_sets[k] for k in range(5)]
    legs_hit_count = sum(1 for h in leg_hits if h)
    win5_hit = _check_win5_combo_hit(record, winners)

    # Calculate unique total stake if not explicitly given
    total_stake = record.get("total_stake")
    if not isinstance(total_stake, int) or total_stake <= 0:
        unique_set: set[tuple[int, ...]] = set()
        formations = record.get("formations")
        if isinstance(formations, list) and formations:
            for f in formations:
                lp = f.get("leg_picks")
                if isinstance(lp, list) and len(lp) == 5:
                    for combo in itertools.product(*([int(x) for x in lst] for lst in lp)):
                        unique_set.add(combo)
            total_stake = len(unique_set) * 100
        else:
            cnt = 1
            for s in leg_sets:
                cnt *= max(1, len(s))
            total_stake = cnt * 100

    payout_yen = int(win5_result.get("payout_yen") or 0)
    actual_return = payout_yen if win5_hit else 0
    net_profit = actual_return - total_stake
    roi_pct = round((actual_return / total_stake) * 100.0, 1) if total_stake > 0 else 0.0

    # Win-probability Brier score across all 5 legs where est_win_probs exist
    brier_terms: list[float] = []
    for k, leg in enumerate(record.get("legs") or []):
        if k >= 5:
            break
        est_probs = leg.get("est_win_probs") or {}
        if isinstance(est_probs, dict):
            for h_key, p_val in est_probs.items():
                try:
                    h_no = int(str(h_key))
                    p = float(p_val)
                    y = 1.0 if h_no == winners[k] else 0.0
                    brier_terms.append((p - y) ** 2)
                except (TypeError, ValueError):
                    continue
    brier_score = round(sum(brier_terms) / len(brier_terms), 4) if brier_terms else None

    return {
        "prediction_id": record.get("prediction_id"),
        "target_date": _normalize_win5_date(str(record.get("target_date") or win5_result.get("target_date", ""))),
        "settled_at": datetime.now(timezone.utc).isoformat(),
        "winning_horse_nos": winners,
        "winning_popularities": win5_result.get("winning_popularities", []),
        "official_payout_yen": payout_yen,
        "leg_hits": leg_hits,
        "legs_hit_count": legs_hit_count,
        "win5_hit": win5_hit,
        "total_stake": total_stake,
        "actual_return": actual_return,
        "net_profit": net_profit,
        "roi_pct": roi_pct,
        "brier_score": brier_score,
    }


def summarize_win5_history(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize cumulative WIN5 ROI, 5/5 hit rate, 4/5 near-miss count, and per-leg accuracy."""
    settled_recs = [r for r in records if isinstance(r.get("settlement"), dict)]
    total_events = len(records)
    settled_events = len(settled_recs)

    total_stake = 0
    total_return = 0
    win5_hits = 0
    near_miss_4 = 0
    leg_hit_counts = [0, 0, 0, 0, 0]
    briers: list[float] = []

    for rec in settled_recs:
        s = rec["settlement"]
        total_stake += int(s.get("total_stake", 0))
        total_return += int(s.get("actual_return", 0))
        if s.get("win5_hit"):
            win5_hits += 1
        elif s.get("legs_hit_count") == 4:
            near_miss_4 += 1
        for k, h in enumerate(s.get("leg_hits") or []):
            if k < 5 and h:
                leg_hit_counts[k] += 1
        if s.get("brier_score") is not None:
            briers.append(float(s["brier_score"]))

    per_leg_accuracy = [
        round((c / settled_events) * 100.0, 1) if settled_events > 0 else 0.0
        for c in leg_hit_counts
    ]
    return {
        "total_recorded_events": total_events,
        "settled_events": settled_events,
        "pending_events": total_events - settled_events,
        "win5_hits": win5_hits,
        "near_miss_4_of_5": near_miss_4,
        "win5_hit_rate_pct": round((win5_hits / settled_events) * 100.0, 1) if settled_events > 0 else 0.0,
        "total_stake": total_stake,
        "total_return": total_return,
        "net_profit": total_return - total_stake,
        "cumulative_roi_pct": round((total_return / total_stake) * 100.0, 1) if total_stake > 0 else 0.0,
        "per_leg_hit_rate_pct": {f"WIN{k+1}": per_leg_accuracy[k] for k in range(5)},
        "avg_brier_score": round(sum(briers) / len(briers), 4) if briers else None,
    }


def format_win5_settlement_markdown(s: dict[str, Any]) -> str:
    sign = "+" if s["net_profit"] >= 0 else ""
    win_str = "-".join(str(x) for x in s["winning_horse_nos"])
    leg_marks = " / ".join(
        f"WIN{k+1}:{'○' if h else '×'}" for k, h in enumerate(s["leg_hits"])
    )
    status = "WIN5的中！" if s["win5_hit"] else f"不的中（{s['legs_hit_count']}/5的中）"
    lines = [
        f"### WIN5 結果精算（`{s['target_date']}`）: **{status}**",
        f"- **確定勝ち馬**: `{win_str}` / **公式払戻**: `{s['official_payout_yen']:,}円`",
        f"- **レース別的中**: {leg_marks}",
        f"- **投資合計 / 払戻合計**: `{s['total_stake']:,}円` / `{s['actual_return']:,}円`（収支 `{sign}{s['net_profit']:,}円` / 回収率 `{s['roi_pct']:.1f}%`）",
    ]
    if s.get("brier_score") is not None:
        lines.append(f"- **確率キャリブレーション (Brier Score)**: `{s['brier_score']:.4f}`")
    return "\n".join(lines)


def format_win5_summary_markdown(summary: dict[str, Any]) -> str:
    sign = "+" if summary["net_profit"] >= 0 else ""
    lines = [
        "### WIN5 通算パフォーマンス＆回収率サマリー",
        f"- **記録回数 / 確定済 / 未確定**: {summary['total_recorded_events']}回 / {summary['settled_events']}回 / {summary['pending_events']}回",
        f"- **5/5的中回数 / 4/5惜敗**: {summary['win5_hits']}回（{summary['win5_hit_rate_pct']:.1f}%） / {summary['near_miss_4_of_5']}回",
        f"- **通算投資 / 通算払戻**: {summary['total_stake']:,}円 / {summary['total_return']:,}円（純損益 `{sign}{summary['net_profit']:,}円` / **回収率 `{summary['cumulative_roi_pct']:.1f}%`**）",
        "- **対象順別 突破率**: "
        + " / ".join(f"{k}: `{v:.1f}%`" for k, v in summary["per_leg_hit_rate_pct"].items()),
    ]
    if summary.get("avg_brier_score") is not None:
        lines.append(f"- **平均 Brier Score**: `{summary['avg_brier_score']:.4f}`")
    return "\n".join(lines)


def _load_json_arg(input_json: str | None, use_stdin: bool) -> dict[str, Any]:
    if use_stdin:
        return json.loads(sys.stdin.read())
    assert input_json is not None
    p = Path(input_json)
    raw = p.read_text(encoding="utf-8") if p.is_file() else input_json
    return json.loads(raw)


def main(argv: list[str] | None = None) -> int:
    _configure_utf8()
    parser = argparse.ArgumentParser(description="競馬予想の履歴保存・結果自動照合・回収率PDCAツール")
    sub = parser.add_subparsers(dest="command", required=True)

    p_rec = sub.add_parser("record", help="確定した予想と買い目をJSONL履歴に保存")
    g_rec = p_rec.add_mutually_exclusive_group(required=True)
    g_rec.add_argument("--input-json", help="予想レコードJSONのパスまたは文字列")
    g_rec.add_argument("--stdin", action="store_true", help="標準入力から予想レコードJSONを読み込む")
    p_rec.add_argument("--history", default=str(_default_history_path()), help="履歴JSONLファイルパス")
    p_rec.add_argument("--overwrite", action="store_true", help="同一race_idの既存記録を置換")

    p_settle = sub.add_parser("settle", help="公式レース結果を取得し、買い目・印を自動採点")
    p_settle.add_argument("--race-id", help="照合する12桁のrace_id")
    p_settle.add_argument("--all-pending", action="store_true", help="未精算の全履歴レースをまとめて照合")
    p_settle.add_argument("--input-json", help="履歴ファイルを使わず単発の予想JSONをその場で採点")
    p_settle.add_argument("--stdin", action="store_true", help="標準入力から単発の予想JSONを読み込んでその場で採点")
    p_settle.add_argument("--history", default=str(_default_history_path()), help="履歴JSONLファイルパス")
    p_settle.add_argument("--save", action="store_true", help="精算結果を履歴JSONLへ保存")
    p_settle.add_argument("--format", choices=("json", "markdown"), default="json")

    p_sum = sub.add_parser("summary", help="精算済み全レースの通算回収率・的中率・券種別ROIを集計")
    p_sum.add_argument("--history", default=str(_default_history_path()), help="履歴JSONLファイルパス")
    p_sum.add_argument("--format", choices=("json", "markdown"), default="json")

    p_wrec = sub.add_parser("win5-record", help="確定したWIN5予想をwin5_predictions.jsonlへ保存")
    g_wrec = p_wrec.add_mutually_exclusive_group(required=True)
    g_wrec.add_argument("--input-json", help="WIN5予想レコードJSONパスまたは文字列")
    g_wrec.add_argument("--stdin", action="store_true", help="標準入力からWIN5予想JSONを読み込む")
    p_wrec.add_argument("--history", default=str(_default_win5_history_path()), help="WIN5履歴JSONLパス")
    p_wrec.add_argument("--overwrite", action="store_true", help="同日の既存WIN5記録を置換")

    p_wset = sub.add_parser("win5-settle", help="公式WIN5結果を取得し、的中・レース別突破率を採点")
    p_wset.add_argument("--date", help="対象開催日 (YYYYMMDD または YYYY-MM-DD)")
    p_wset.add_argument("--all-pending", action="store_true", help="未精算WIN5履歴をまとめて照合")
    p_wset.add_argument("--input-json", help="単発WIN5予想JSONパスまたは文字列")
    p_wset.add_argument("--stdin", action="store_true", help="標準入力から単発WIN5予想JSONを読み込む")
    p_wset.add_argument("--history", default=str(_default_win5_history_path()), help="WIN5履歴JSONLパス")
    p_wset.add_argument("--save", action="store_true", help="精算結果を履歴へ保存")
    p_wset.add_argument("--format", choices=("json", "markdown"), default="json")

    p_wsum = sub.add_parser("win5-summary", help="WIN5通算回収率・5/5的中率・脚別突破率を集計")
    p_wsum.add_argument("--history", default=str(_default_win5_history_path()), help="WIN5履歴JSONLパス")
    p_wsum.add_argument("--format", choices=("json", "markdown"), default="json")

    args = parser.parse_args(argv)
    try:
        if args.command == "record":
            rec = _load_json_arg(args.input_json, args.stdin)
            saved = record_prediction(rec, Path(args.history), overwrite=args.overwrite)
            print(json.dumps({"status": "recorded", "history_path": args.history, "record": saved}, ensure_ascii=False, indent=2))
            return 0

        if args.command == "settle":
            hist_path = Path(args.history)
            if args.input_json or args.stdin:
                rec = _load_json_arg(args.input_json, args.stdin)
                rid = args.race_id or str(rec.get("race_id", "")).strip()
                if not rid:
                    raise ValueError("race_id を指定するか、JSON内に含めてください。")
                race_res = fetch_race_result(rid)
                settled = evaluate_prediction_record(rec, race_res)
                if args.format == "markdown":
                    print(format_settlement_markdown(settled))
                else:
                    print(json.dumps(settled, ensure_ascii=False, indent=2))
                return 0

            records = load_history(hist_path)
            targets = [
                r
                for r in records
                if (args.race_id and str(r.get("race_id")) == args.race_id)
                or (args.all_pending and not r.get("settlement"))
            ]
            if not targets:
                raise ValueError("照合対象の予想レコードが履歴に見つかりません。")

            settlements: list[dict[str, Any]] = []
            for rec in targets:
                rid = str(rec.get("race_id", ""))
                race_res = fetch_race_result(rid)
                if not race_res["settled"]:
                    continue
                settled = evaluate_prediction_record(rec, race_res)
                rec["settlement"] = settled
                settlements.append(settled)

            if args.save and settlements:
                save_history(hist_path, records)

            if args.format == "markdown":
                print("\n\n".join(format_settlement_markdown(s) for s in settlements))
            else:
                out = settlements[0] if len(settlements) == 1 else {"settled_count": len(settlements), "settlements": settlements}
                print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

        if args.command == "summary":
            records = load_history(Path(args.history))
            summary = summarize_history(records)
            if args.format == "markdown":
                print(format_summary_markdown(summary))
            else:
                print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0

        if args.command == "win5-record":
            rec = _load_json_arg(args.input_json, args.stdin)
            saved = record_win5_prediction(rec, Path(args.history), overwrite=args.overwrite)
            print(json.dumps({"status": "recorded", "history_path": args.history, "record": saved}, ensure_ascii=False, indent=2))
            return 0

        if args.command == "win5-settle":
            hist_path = Path(args.history)
            if args.input_json or args.stdin:
                rec = _load_json_arg(args.input_json, args.stdin)
                d_arg = args.date or rec.get("target_date")
                if not d_arg:
                    raise ValueError("--date または JSON内 target_date を指定してください。")
                w5_res = fwb.fetch_win5_page(date=str(d_arg))
                settled = evaluate_win5_record(rec, w5_res)
                print(format_win5_settlement_markdown(settled) if args.format == "markdown" else json.dumps(settled, ensure_ascii=False, indent=2))
                return 0

            records = load_history(hist_path)
            target_d = _normalize_win5_date(args.date) if args.date else ""
            targets = [
                r
                for r in records
                if (target_d and _normalize_win5_date(str(r.get("target_date", ""))) == target_d)
                or (args.all_pending and not r.get("settlement"))
            ]
            if not targets:
                raise ValueError("照合対象のWIN5予想レコードが履歴に見つかりません。")

            settlements: list[dict[str, Any]] = []
            for rec in targets:
                w5_res = fwb.fetch_win5_page(date=str(rec.get("target_date", "")))
                if not w5_res["settled"]:
                    continue
                settled = evaluate_win5_record(rec, w5_res)
                rec["settlement"] = settled
                settlements.append(settled)

            if args.save and settlements:
                save_history(hist_path, records)

            if args.format == "markdown":
                print("\n\n".join(format_win5_settlement_markdown(s) for s in settlements))
            else:
                out = settlements[0] if len(settlements) == 1 else {"settled_count": len(settlements), "settlements": settlements}
                print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

        # win5-summary
        records = load_history(Path(args.history))
        summary = summarize_win5_history(records)
        print(format_win5_summary_markdown(summary) if args.format == "markdown" else json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, HTTPError, URLError, json.JSONDecodeError, OSError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
