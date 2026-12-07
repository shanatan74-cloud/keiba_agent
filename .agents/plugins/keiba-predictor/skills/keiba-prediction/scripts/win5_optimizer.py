#!/usr/bin/env python3
"""Deterministic WIN5 combination optimizer, EV/payout simulator, and duplicate-combo validator."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import itertools
import json
import math
from pathlib import Path
import statistics
import sys
from typing import Any

WIN5_BASE_PAYOUT_RATE = 0.70
WIN5_MAX_PAYOUT_YEN = 600_000_000
DEFAULT_ESTIMATED_POOL_YEN = 600_000_000
JRA_WIN_PAYOUT_RATE = 0.80
VALID_MODES = ("balanced", "max_hit", "max_ev", "manual")
MAX_EXACT_ENUM_COMBOS = 20_000


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except OSError:
                pass


def _is_valid_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_valid_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


@dataclass
class CandidateHorse:
    horse_no: int
    name: str
    est_win_prob: float
    win_odds: float | None
    market_share: float
    overlay_ratio: float
    selected: bool = False


def _parse_legs(raw_legs: Any, errors: list[str], warnings: list[str]) -> list[dict[str, Any]]:
    if not isinstance(raw_legs, list) or len(raw_legs) != 5:
        errors.append("legs は WIN1〜WIN5 のちょうど5レース分の配列である必要があります。")
        return []

    parsed_legs: list[dict[str, Any]] = []
    missing_odds_warned = False

    for leg_idx, leg in enumerate(raw_legs, start=1):
        if not isinstance(leg, dict):
            errors.append(f"legs[{leg_idx}] はオブジェクトである必要があります。")
            continue
        raw_cands = leg.get("candidates")
        if not isinstance(raw_cands, list) or not raw_cands:
            errors.append(f"legs[{leg_idx}].candidates に1頭以上の候補馬が必要です。")
            continue

        temp_cands: list[dict[str, Any]] = []
        raw_market_shares: list[float | None] = []
        for c_idx, c in enumerate(raw_cands, start=1):
            if not isinstance(c, dict):
                errors.append(f"legs[{leg_idx}].candidates[{c_idx}] はオブジェクトである必要があります。")
                continue
            hno = c.get("horse_no")
            p = c.get("est_win_prob")
            odds = c.get("win_odds")
            name = str(c.get("name", f"馬{hno}") or f"馬{hno}")
            if not _is_valid_int(hno) or hno <= 0:
                errors.append(f"legs[{leg_idx}].candidates[{c_idx}].horse_no は正の整数で指定してください。")
                continue
            if not _is_valid_number(p) or not (0.0 < float(p) < 1.0):
                errors.append(
                    f"legs[{leg_idx}].candidates[{c_idx}].est_win_prob は 0 より大きく 1 未満で指定してください。"
                )
                continue

            odds_val: float | None = None
            mkt_raw: float | None = None
            if odds is not None:
                if not _is_valid_number(odds) or float(odds) <= 1.0:
                    errors.append(
                        f"legs[{leg_idx}].candidates[{c_idx}].win_odds は 1.0 より大きい数値で指定してください。"
                    )
                    continue
                odds_val = float(odds)
                mkt_raw = JRA_WIN_PAYOUT_RATE / odds_val

            temp_cands.append(
                {
                    "horse_no": int(hno),
                    "name": name,
                    "est_win_prob": float(p),
                    "win_odds": odds_val,
                    "selected": bool(c.get("selected", False)),
                }
            )
            raw_market_shares.append(mkt_raw)

        # Normalize market shares if implied shares exceed 1.0; fill missing odds neutrally.
        valid_shares = [s for s in raw_market_shares if s is not None]
        sum_shares = sum(valid_shares)
        norm_factor = sum_shares if sum_shares > 1.0 else 1.0

        candidates: list[CandidateHorse] = []
        for item, mkt_raw in zip(temp_cands, raw_market_shares):
            if mkt_raw is not None:
                mkt = mkt_raw / norm_factor
            else:
                mkt = item["est_win_prob"]
                if not missing_odds_warned:
                    warnings.append(
                        "注記: win_odds 未指定の候補馬については推定勝率と同等（オーバーレイ=1.0）として配当試算しています。"
                    )
                    missing_odds_warned = True
            mkt = max(1e-6, min(0.999, mkt))
            overlay = round(item["est_win_prob"] / mkt, 3)
            candidates.append(
                CandidateHorse(
                    horse_no=item["horse_no"],
                    name=item["name"],
                    est_win_prob=item["est_win_prob"],
                    win_odds=item["win_odds"],
                    market_share=round(mkt, 5),
                    overlay_ratio=overlay,
                    selected=item["selected"],
                )
            )

        parsed_legs.append(
            {
                "leg_no": leg.get("leg_no", leg_idx),
                "race_id": str(leg.get("race_id", "")),
                "label": str(leg.get("label", f"WIN{leg_idx}")),
                "candidates": candidates,
            }
        )

    return parsed_legs


def _build_unique_combos_from_formations(
    parsed_legs: list[dict[str, Any]],
    formations: list[dict[str, Any]],
    errors: list[str],
) -> tuple[list[tuple[int, ...]], int, int]:
    """Expand 1+ formations into sorted unique 5-horse tuples, tracking duplicate counts."""
    cand_nos_by_leg = [{c.horse_no for c in leg["candidates"]} for leg in parsed_legs]
    raw_total = 0
    unique_set: set[tuple[int, ...]] = set()

    for f_idx, form in enumerate(formations, start=1):
        picks = form.get("leg_picks")
        if not isinstance(picks, list) or len(picks) != 5:
            errors.append(f"formations[{f_idx}].leg_picks は5レース分の馬番リスト配列である必要があります。")
            continue
        clean_lists: list[list[int]] = []
        form_prod = 1
        for k, leg_list in enumerate(picks):
            if not isinstance(leg_list, list) or not leg_list:
                errors.append(f"formations[{f_idx}].leg_picks[{k+1}] が空です。")
                clean_lists = []
                break
            deduped = list(dict.fromkeys(int(x) for x in leg_list))
            missing = [x for x in deduped if x not in cand_nos_by_leg[k]]
            if missing:
                errors.append(
                    f"formations[{f_idx}] の WIN{k+1} 馬番 {missing} が candidates に存在しません。"
                )
            clean_lists.append(deduped)
            form_prod *= len(deduped)

        if len(clean_lists) == 5 and not errors:
            raw_total += form_prod
            if raw_total > MAX_EXACT_ENUM_COMBOS * 4:
                errors.append(
                    f"総展開点数が上限（{MAX_EXACT_ENUM_COMBOS * 4:,}点）を超えています。"
                )
                return [], raw_total, 0
            for combo in itertools.product(*clean_lists):
                unique_set.add(combo)

    sorted_combos = sorted(unique_set)
    duplicates_removed = max(0, raw_total - len(sorted_combos))
    return sorted_combos, raw_total, duplicates_removed


def _evaluate_combo_metrics(
    parsed_legs: list[dict[str, Any]],
    unique_combos: list[tuple[int, ...]],
    effective_payout_rate: float,
    total_combos_count: int | None = None,
    selected_by_leg: list[list[CandidateHorse]] | None = None,
) -> dict[str, Any]:
    """Compute exact hit probability, EV, estimated payout distribution, and torigami count."""
    cand_map_by_leg = [{c.horse_no: c for c in leg["candidates"]} for leg in parsed_legs]
    n_combos = total_combos_count if total_combos_count is not None else len(unique_combos)
    total_stake = n_combos * 100

    # Analytical fast path for huge formations beyond exact enumeration threshold
    if selected_by_leg is not None and n_combos > MAX_EXACT_ENUM_COMBOS:
        p_hit = 1.0
        q_hit = 1.0
        for leg_sel in selected_by_leg:
            p_hit *= sum(c.est_win_prob for c in leg_sel)
            q_hit *= sum(c.market_share for c in leg_sel)
        avg_payout = min(WIN5_MAX_PAYOUT_YEN, round((100.0 * effective_payout_rate) / max(q_hit / n_combos, 1e-12) / 10.0) * 10)
        exp_ret = p_hit * avg_payout
        ev = round(exp_ret / total_stake, 3) if total_stake > 0 else 0.0
        return {
            "hit_probability": round(p_hit, 6),
            "expected_return_yen": round(exp_ret),
            "portfolio_ev": ev,
            "min_estimated_payout": None,
            "median_estimated_payout": avg_payout,
            "max_estimated_payout": None,
            "torigami_combo_count": None,
            "capped_6oku_combos": 0,
            "top_ev_combos": [],
        }

    total_p = 0.0
    total_exp_ret = 0.0
    payouts: list[int] = []
    torigami_count = 0
    capped_count = 0
    combo_preview: list[dict[str, Any]] = []

    for combo in unique_combos:
        p_c = 1.0
        q_c = 1.0
        for leg_idx, hno in enumerate(combo):
            cand = cand_map_by_leg[leg_idx][hno]
            p_c *= cand.est_win_prob
            q_c *= cand.market_share

        raw_payout = (100.0 * effective_payout_rate) / max(q_c, 1e-12)
        if raw_payout >= WIN5_MAX_PAYOUT_YEN:
            est_payout = WIN5_MAX_PAYOUT_YEN
            capped_count += 1
        else:
            est_payout = max(100, int(round(raw_payout / 10.0)) * 10)

        exp_c = p_c * est_payout
        total_p += p_c
        total_exp_ret += exp_c
        payouts.append(est_payout)
        if est_payout < total_stake:
            torigami_count += 1
        combo_preview.append(
            {
                "combo": "-".join(str(x) for x in combo),
                "hit_prob_pct": round(p_c * 100.0, 4),
                "est_payout_yen": est_payout,
                "combo_ev": round((p_c * est_payout) / 100.0, 3),
            }
        )

    combo_preview.sort(key=lambda x: x["combo_ev"], reverse=True)
    portfolio_ev = round(total_exp_ret / total_stake, 3) if total_stake > 0 else 0.0

    return {
        "hit_probability": round(total_p, 6),
        "expected_return_yen": round(total_exp_ret),
        "portfolio_ev": portfolio_ev,
        "min_estimated_payout": min(payouts) if payouts else 0,
        "median_estimated_payout": int(statistics.median(payouts)) if payouts else 0,
        "max_estimated_payout": max(payouts) if payouts else 0,
        "torigami_combo_count": torigami_count,
        "capped_6oku_combos": capped_count,
        "top_ev_combos": combo_preview[:5],
    }


def _solve_optimal_counts(
    parsed_legs: list[dict[str, Any]],
    mode: str,
    max_combos: int,
    max_horses_per_leg: int,
    min_win_prob: float,
    effective_payout_rate: float,
) -> tuple[list[list[CandidateHorse]], dict[str, Any]]:
    """Find the exact optimal horse subset per leg within max_combos."""
    sorted_pools: list[list[CandidateHorse]] = []
    for leg in parsed_legs:
        pool = list(leg["candidates"])
        if mode == "max_ev":
            eligible = [c for c in pool if c.est_win_prob >= min_win_prob]
            if not eligible:
                eligible = pool
            eligible.sort(key=lambda c: (c.overlay_ratio, c.est_win_prob), reverse=True)
            sorted_pools.append(eligible[:max_horses_per_leg])
        elif mode == "max_hit":
            pool.sort(key=lambda c: (c.est_win_prob, c.overlay_ratio), reverse=True)
            sorted_pools.append(pool[:max_horses_per_leg])
        else:  # balanced
            pool.sort(
                key=lambda c: c.est_win_prob * (max(c.overlay_ratio, 0.25) ** 0.5),
                reverse=True,
            )
            sorted_pools.append(pool[:max_horses_per_leg])

    # Precompute prefix cumulative sums of est_win_prob and harmonic-like payout factor per leg
    leg_prefix_p: list[list[float]] = []
    leg_prefix_q: list[list[float]] = []
    for pool in sorted_pools:
        ps, qs = [], []
        sp, sq = 0.0, 0.0
        for c in pool:
            sp += c.est_win_prob
            sq += c.market_share
            ps.append(sp)
            qs.append(sq)
        leg_prefix_p.append(ps)
        leg_prefix_q.append(qs)

    best_score: tuple[float, ...] | None = None
    best_counts: list[int] = [1, 1, 1, 1, 1]

    # Exact recursive search over (n1, n2, n3, n4, n5) with prod(n_k) <= max_combos
    def _dfs(leg_idx: int, curr_counts: list[int], curr_prod: int) -> None:
        nonlocal best_score, best_counts
        if leg_idx == 5:
            p_hit = 1.0
            q_hit = 1.0
            for k, n in enumerate(curr_counts):
                p_hit *= leg_prefix_p[k][n - 1]
                q_hit *= leg_prefix_q[k][n - 1]

            # Exact expected return without payout cap vs quick cap approximation
            # Note: since prod(selected) = P_hit and sum(1/q) factors over legs,
            # E[Return] = sum_{combos} p_c * min(6e8, 100 * r_eff / q_c).
            # For <= 2000 combos in search, compute fast product when un-capped:
            # sum_{c} p_c * (100 * r_eff / q_c) = 100 * r_eff * prod_k (sum_{i=1..n_k} p_{k,i} / q_{k,i})
            ev_sum = 100.0 * effective_payout_rate
            for k, n in enumerate(curr_counts):
                ev_sum *= sum(
                    sorted_pools[k][i].est_win_prob / sorted_pools[k][i].market_share
                    for i in range(n)
                )
            portfolio_ev = ev_sum / (curr_prod * 100.0)

            if mode == "max_hit":
                score = (round(p_hit, 10), round(portfolio_ev, 6), -curr_prod)
            elif mode == "max_ev":
                # Highest portfolio EV; mild bonus for using positive-EV breadth when tied
                score = (round(portfolio_ev, 6), round(p_hit, 8), curr_prod)
            else:  # balanced
                score = (
                    round(math.log(max(p_hit, 1e-12)) + 0.85 * math.log(max(portfolio_ev, 1e-6)), 8),
                    round(p_hit, 8),
                    curr_prod,
                )

            if best_score is None or score > best_score:
                best_score = score
                best_counts = list(curr_counts)
            return

        max_n = len(sorted_pools[leg_idx])
        for n in range(1, max_n + 1):
            new_prod = curr_prod * n
            if new_prod > max_combos:
                break
            curr_counts.append(n)
            _dfs(leg_idx + 1, curr_counts, new_prod)
            curr_counts.pop()

    _dfs(0, [], 1)
    selected_by_leg = [sorted_pools[k][: best_counts[k]] for k in range(5)]
    return selected_by_leg, {"counts": best_counts}


def optimize_win5(plan: dict[str, Any]) -> dict[str, Any]:
    """Optimize or validate a WIN5 formation plan and return full quantitative metrics."""
    errors: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []

    if not isinstance(plan, dict):
        return _error_result(0, "balanced", ["入力JSONのルートはオブジェクトである必要があります。"])

    budget = plan.get("budget")
    if not _is_valid_int(budget) or budget < 100:
        errors.append("budget は 100 以上の整数（円）で指定してください。")
        budget_val = 0
    else:
        budget_val = budget

    mode = str(plan.get("mode", "balanced")).strip()
    if mode not in VALID_MODES:
        errors.append(f"mode '{mode}' は不正です。{', '.join(VALID_MODES)} のいずれかを指定してください。")

    carryover_yen = plan.get("carryover_yen", 0)
    if not _is_valid_int(carryover_yen) or carryover_yen < 0:
        errors.append("carryover_yen は 0 以上の整数で指定してください。")
        carryover_val = 0
    else:
        carryover_val = carryover_yen

    pool_yen = plan.get("estimated_pool_yen", DEFAULT_ESTIMATED_POOL_YEN)
    if not _is_valid_int(pool_yen) or pool_yen <= 0:
        pool_yen_val = DEFAULT_ESTIMATED_POOL_YEN
    else:
        pool_yen_val = pool_yen

    max_horses_per_leg = plan.get("max_horses_per_leg", 6)
    if not _is_valid_int(max_horses_per_leg) or max_horses_per_leg < 1:
        max_horses_val = 6
    else:
        max_horses_val = max_horses_per_leg

    min_win_prob = plan.get("min_win_prob", 0.02)
    min_win_prob_val = float(min_win_prob) if _is_valid_number(min_win_prob) else 0.02

    parsed_legs = _parse_legs(plan.get("legs"), errors, warnings)
    if errors:
        return _error_result(budget_val, mode, errors, warnings)

    effective_payout_rate = round(WIN5_BASE_PAYOUT_RATE + (carryover_val / pool_yen_val), 4)
    if carryover_val > 0:
        notes.append(
            f"キャリーオーバー {carryover_val:,}円 加味により実効払戻率は {effective_payout_rate * 100:.1f}%（通常70.0%）として評価しています。"
        )

    max_combos = budget_val // 100
    raw_formations = plan.get("formations")

    if mode == "manual" and isinstance(raw_formations, list) and raw_formations:
        unique_combos, raw_count, dup_removed = _build_unique_combos_from_formations(
            parsed_legs, raw_formations, errors
        )
        if errors:
            return _error_result(budget_val, mode, errors, warnings)
        total_combos = len(unique_combos)
        total_stake = total_combos * 100
        metrics = _evaluate_combo_metrics(
            parsed_legs, unique_combos, effective_payout_rate, total_combos_count=total_combos
        )
        # Reconstruct union picks per leg for reporting
        picked_sets = [set() for _ in range(5)]
        for c in unique_combos:
            for k, h in enumerate(c):
                picked_sets[k].add(h)
        selected_by_leg = [
            [cand for cand in parsed_legs[k]["candidates"] if cand.horse_no in picked_sets[k]]
            for k in range(5)
        ]
        formations_out = raw_formations
    elif mode == "manual":
        selected_by_leg = []
        for k, leg in enumerate(parsed_legs, start=1):
            sel = [c for c in leg["candidates"] if c.selected]
            if not sel:
                errors.append(
                    f"manual モードでは WIN{k} に selected: true の馬（または formations）が必要です。"
                )
            selected_by_leg.append(sel)
        if errors:
            return _error_result(budget_val, mode, errors, warnings)

        total_combos = 1
        for sel in selected_by_leg:
            total_combos *= len(sel)
        raw_count = total_combos
        dup_removed = 0
        total_stake = total_combos * 100
        unique_combos = (
            sorted(itertools.product(*([c.horse_no for c in sel] for sel in selected_by_leg)))
            if total_combos <= MAX_EXACT_ENUM_COMBOS
            else []
        )
        metrics = _evaluate_combo_metrics(
            parsed_legs,
            unique_combos,
            effective_payout_rate,
            total_combos_count=total_combos,
            selected_by_leg=selected_by_leg,
        )
        formations_out = [
            {
                "name": "単一フォーメーション",
                "leg_picks": [[c.horse_no for c in sel] for sel in selected_by_leg],
            }
        ]
    else:
        selected_by_leg, _ = _solve_optimal_counts(
            parsed_legs,
            mode=mode,
            max_combos=max_combos,
            max_horses_per_leg=max_horses_val,
            min_win_prob=min_win_prob_val,
            effective_payout_rate=effective_payout_rate,
        )
        total_combos = 1
        for sel in selected_by_leg:
            total_combos *= len(sel)
        raw_count = total_combos
        dup_removed = 0
        total_stake = total_combos * 100
        unique_combos = (
            sorted(itertools.product(*([c.horse_no for c in sel] for sel in selected_by_leg)))
            if total_combos <= MAX_EXACT_ENUM_COMBOS
            else []
        )
        metrics = _evaluate_combo_metrics(
            parsed_legs,
            unique_combos,
            effective_payout_rate,
            total_combos_count=total_combos,
            selected_by_leg=selected_by_leg,
        )
        formations_out = [
            {
                "name": f"最適化({mode})",
                "leg_picks": [[c.horse_no for c in sel] for sel in selected_by_leg],
            }
        ]

    remaining_budget = budget_val - total_stake
    budget_ok = total_stake <= budget_val and not errors
    if not budget_ok:
        warnings.append(
            f"総投資額 {total_stake:,}円（{total_combos:,}点）が予算 {budget_val:,}円 を {total_stake - budget_val:,}円 超過しています。"
        )
    if metrics.get("torigami_combo_count") and metrics["torigami_combo_count"] > 0:
        warnings.append(
            f"トリガミ注意組合せが {metrics['torigami_combo_count']:,}通り 含まれます（ガチガチ決着時に推定払戻が総投資額 {total_stake:,}円 を下回ります）。"
        )
    if metrics["portfolio_ev"] < 0.85 and carryover_val == 0:
        warnings.append(
            f"ポートフォリオ期待値 (EV={metrics['portfolio_ev']:.2f}) が低めです。WIN5の通常払戻率は70%のため、妙味馬の組み込みまたは点数圧縮を推奨します。"
        )
    if dup_removed > 0:
        notes.append(
            f"複数フォーメーション間の重複 {dup_removed}点 を自動除外しました（延べ {raw_count}点 → 実質 {total_combos}点）。"
        )

    leg_selections = []
    for leg, sel in zip(parsed_legs, selected_by_leg):
        sel_p = round(sum(c.est_win_prob for c in sel), 4)
        leg_selections.append(
            {
                "leg_no": leg["leg_no"],
                "race_id": leg["race_id"],
                "label": leg["label"],
                "pick_count": len(sel),
                "leg_hit_prob": sel_p,
                "picks": [asdict(c) for c in sel],
            }
        )

    return {
        "budget": budget_val,
        "mode": mode,
        "carryover_yen": carryover_val,
        "effective_payout_rate": effective_payout_rate,
        "total_combos": total_combos,
        "raw_combos_before_dedup": raw_count,
        "duplicate_combos_removed": dup_removed,
        "total_stake": total_stake,
        "remaining_budget": remaining_budget,
        "budget_ok": budget_ok,
        "leg_selections": leg_selections,
        "formations": formations_out,
        **metrics,
        "notes": notes,
        "warnings": warnings,
        "errors": errors,
    }


def _error_result(
    budget: int, mode: str, errors: list[str], warnings: list[str] | None = None
) -> dict[str, Any]:
    return {
        "budget": budget,
        "mode": mode,
        "carryover_yen": 0,
        "effective_payout_rate": WIN5_BASE_PAYOUT_RATE,
        "total_combos": 0,
        "raw_combos_before_dedup": 0,
        "duplicate_combos_removed": 0,
        "total_stake": 0,
        "remaining_budget": budget,
        "budget_ok": False,
        "leg_selections": [],
        "formations": [],
        "hit_probability": 0.0,
        "expected_return_yen": 0,
        "portfolio_ev": 0.0,
        "min_estimated_payout": 0,
        "median_estimated_payout": 0,
        "max_estimated_payout": 0,
        "torigami_combo_count": 0,
        "capped_6oku_combos": 0,
        "top_ev_combos": [],
        "notes": [],
        "warnings": warnings or [],
        "errors": errors,
    }


def format_markdown(result: dict[str, Any]) -> str:
    lines: list[str] = []
    if result["errors"]:
        lines.append("### WIN5 最適化エラー")
        for e in result["errors"]:
            lines.append(f"- [エラー] {e}")
        return "\n".join(lines)

    lines.append("### WIN5 フォーメーション最適化結果")
    lines.append("| 順 | 対象レース | 点数 | 突破確率 | 選択馬（馬番 馬名 / 推定勝率 / 単勝 / Overlay） |")
    lines.append("|---:|---|---:|---:|---|")
    for leg in result["leg_selections"]:
        picks_str = " / ".join(
            f"**{p['horse_no']}{p['name']}** ({p['est_win_prob']*100:.1f}%・{p['win_odds']:.1f}倍・OL:{p['overlay_ratio']:.2f})"
            if p["win_odds"] is not None
            else f"**{p['horse_no']}{p['name']}** ({p['est_win_prob']*100:.1f}%)"
            for p in leg["picks"]
        )
        lines.append(
            f"| WIN{leg['leg_no']} | {leg['label']} | {leg['pick_count']}点 | {leg['leg_hit_prob']*100:.1f}% | {picks_str} |"
        )

    b_status = "OK（予算内）" if result["budget_ok"] else "NG（予算超過）"
    counts_expr = " × ".join(str(l["pick_count"]) for l in result["leg_selections"])
    lines.append("")
    lines.append(f"- **買目点数構成**: `{counts_expr}` = **{result['total_combos']:,}点**（重複除外後）")
    lines.append(
        f"- **合計投資額 / 予算**: **{result['total_stake']:,}円** / {result['budget']:,}円（{b_status}・残額 {result['remaining_budget']:,}円）"
    )
    lines.append(f"- **最適化モード**: `{result['mode']}` / 実効払戻率 `{result['effective_payout_rate']*100:.1f}%`")
    lines.append(f"- **WIN5 理論的中率**: `{result['hit_probability']*100:.3f}%`")
    lines.append(
        f"- **ポートフォリオ期待値 (EV)**: **`{result['portfolio_ev']:.2f}`**（期待回収額 {result['expected_return_yen']:,}円）"
    )
    if result.get("min_estimated_payout") is not None:
        lines.append(
            f"- **推定払戻レンジ**: `{result['min_estimated_payout']:,}円` 〜 中央値 `{result['median_estimated_payout']:,}円` 〜 上限 `{result['max_estimated_payout']:,}円`（トリガミ組合せ: {result['torigami_combo_count']}通り）"
        )

    for n in result.get("notes") or []:
        lines.append(f"- **補足**: {n}")
    if result.get("warnings"):
        lines.append("- **警告一覧**:")
        for w in result["warnings"]:
            lines.append(f"  - {w}")
    return "\n".join(lines)


def _load_input(input_json: str | None, use_stdin: bool) -> dict[str, Any]:
    if use_stdin:
        return json.loads(sys.stdin.read())
    assert input_json is not None
    p = Path(input_json)
    raw = p.read_text(encoding="utf-8") if p.is_file() else input_json
    return json.loads(raw)


def main(argv: list[str] | None = None) -> int:
    _configure_utf8()
    parser = argparse.ArgumentParser(description="WIN5 組合せ最適化・EV・トリガミ検証ツール")
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--input-json", help="入力JSONファイルパスまたはJSON文字列")
    src.add_argument("--stdin", action="store_true", help="標準入力からJSONを読み込む")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    parser.add_argument("--strict", action="store_true", help="予算超過・エラー時に終了コード1")

    args = parser.parse_args(argv)
    try:
        plan = _load_input(args.input_json, args.stdin)
    except (OSError, json.JSONDecodeError) as exc:
        err = _error_result(0, "balanced", [f"JSON読み込みエラー: {exc}"])
        print(format_markdown(err) if args.format == "markdown" else json.dumps(err, ensure_ascii=False, indent=2))
        return 1

    res = optimize_win5(plan)
    print(format_markdown(res) if args.format == "markdown" else json.dumps(res, ensure_ascii=False, indent=2))
    if args.strict and (not res["budget_ok"] or res["errors"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
