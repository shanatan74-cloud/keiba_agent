#!/usr/bin/env python3
"""Deterministic bet stake allocation, synthetic odds, and torigami validator."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

VALID_MODES = ("manual", "equal", "dutch", "kelly")
MULTI_HIT_TYPES = ("ワイド", "複勝")
TRIFECTA_TYPES = ("3連単", "三連単")
TRIO_TYPES = ("3連複", "三連複")
EXCLUSIVE_BET_TYPE_CANONICAL: dict[str, str] = {
    "単勝": "単勝",
    "枠連": "枠連",
    "馬連": "馬連",
    "馬単": "馬単",
    "3連複": "3連複",
    "三連複": "3連複",
    "3連単": "3連単",
    "三連単": "3連単",
}
JRA_PAYOUT_RATES: dict[str, float] = {
    "単勝": 0.80,
    "複勝": 0.80,
    "枠連": 0.775,
    "馬連": 0.775,
    "ワイド": 0.775,
    "馬単": 0.75,
    "3連複": 0.75,
    "三連複": 0.75,
    "3連単": 0.725,
    "三連単": 0.725,
}


@dataclass
class TicketResult:
    """Calculated payout and profitability metrics for a single betting ticket."""

    type: str
    selection: str
    odds: float
    stake: int
    expected_return: int
    net_profit: int
    is_torigami: bool
    note: str = ""
    est_prob: float | None = None
    implied_prob: float | None = None
    ev: float | None = None
    edge: float | None = None
    kelly_fraction_full: float | None = None


def _configure_utf8() -> None:
    """Ensure stdout and stderr emit UTF-8 on Windows consoles."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except OSError:
                pass


def _is_valid_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_valid_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _allocate_equal(budget: int, count: int) -> list[int]:
    per_ticket = (budget // count // 100) * 100
    return [per_ticket for _ in range(count)]


def _allocate_dutch(budget: int, odds_list: list[float]) -> list[int]:
    """Allocate stakes in 100-yen units to balance projected returns without exceeding budget."""
    weights = [1.0 / o for o in odds_list]
    total_weight = sum(weights)
    stakes = [
        max(100, int((budget * w / total_weight) // 100) * 100)
        for w in weights
    ]

    # Trim 100-yen units if rounding caused total to exceed budget.
    while sum(stakes) > budget:
        reducible = [i for i, s in enumerate(stakes) if s > 100]
        if not reducible:
            break
        idx = max(reducible, key=lambda i: (stakes[i] * odds_list[i], stakes[i]))
        stakes[idx] -= 100

    # Distribute leftover 100-yen units to the lowest projected return ticket.
    while budget - sum(stakes) >= 100:
        idx = min(range(len(stakes)), key=lambda i: (stakes[i] * odds_list[i], stakes[i]))
        stakes[idx] += 100

    return stakes


def _allocate_kelly(
    budget: int,
    odds_list: list[float],
    prob_list: list[float],
    kelly_fraction: float = 0.25,
) -> list[int]:
    """Allocate stakes in 100-yen units using fractional Kelly sizing capped at budget."""
    raw_fracs: list[float] = []
    for odds, prob in zip(odds_list, prob_list):
        full_f = (odds * prob - 1.0) / (odds - 1.0) if odds > 1.0 else 0.0
        raw_fracs.append(max(0.0, full_f) * kelly_fraction)

    total_f = sum(raw_fracs)
    if total_f <= 0.0:
        return [0 for _ in odds_list]

    scale = 1.0 / total_f if total_f > 1.0 else 1.0
    stakes = [int((budget * (f * scale)) // 100) * 100 for f in raw_fracs]

    # Ensure positive-EV bets with tiny non-zero Kelly get 100 yen if budget permits.
    for idx in sorted(
        (i for i, f in enumerate(raw_fracs) if f > 0 and stakes[i] == 0),
        key=lambda i: raw_fracs[i],
        reverse=True,
    ):
        if sum(stakes) + 100 <= budget:
            stakes[idx] = 100

    # Trim if needed (defensive guard).
    while sum(stakes) > budget:
        reducible = [i for i, s in enumerate(stakes) if s >= 100]
        if not reducible:
            break
        idx = min(reducible, key=lambda i: raw_fracs[i])
        stakes[idx] -= 100

    return stakes


def _normalize_selection_set(bet_type: str, selection: str) -> tuple[str, tuple[int, ...]] | None:
    """Return canonical unordered 3-horse key for 3連複 / 3連単 overlap inspection."""
    if bet_type not in TRIO_TYPES and bet_type not in TRIFECTA_TYPES:
        return None
    nums = [int(n) for n in re.findall(r"\d+", selection)]
    if len(nums) != 3:
        return None
    kind = "3連複" if bet_type in TRIO_TYPES else "3連単"
    return kind, tuple(sorted(nums))


def evaluate_bet_plan(plan: dict[str, Any], require_trifecta: bool | None = None) -> dict[str, Any]:
    """Validate a betting plan and compute stakes, EV, Kelly sizing, synthetic odds, and warnings."""
    errors: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []

    if not isinstance(plan, dict):
        return _error_result(0, "manual", ["入力JSONのルートはオブジェクトである必要があります。"])

    budget = plan.get("budget")
    if not _is_valid_int(budget) or budget < 100:
        errors.append("budget は 100 以上の整数（円）で指定してください。")
        budget_val = 0
    else:
        budget_val = budget

    mode = plan.get("allocation_mode", "manual")
    if mode not in VALID_MODES:
        errors.append(
            f"allocation_mode '{mode}' は不正です。{', '.join(VALID_MODES)} のいずれかを指定してください。"
        )

    kelly_fraction = plan.get("kelly_fraction", 0.25)
    if not _is_valid_number(kelly_fraction) or not (0.0 < float(kelly_fraction) <= 1.0):
        errors.append("kelly_fraction は 0 より大きく 1.0 以下の数値で指定してください。")
        kelly_fraction_val = 0.25
    else:
        kelly_fraction_val = float(kelly_fraction)

    min_ev = plan.get("min_ev", 1.0)
    if not _is_valid_number(min_ev) or float(min_ev) <= 0.0:
        min_ev_val = 1.0
    else:
        min_ev_val = float(min_ev)

    must_have_trifecta = (
        bool(require_trifecta)
        if require_trifecta is not None
        else bool(plan.get("require_trifecta", False))
    )

    raw_tickets = plan.get("tickets")
    if not isinstance(raw_tickets, list) or len(raw_tickets) == 0:
        errors.append("tickets は 1 件以上の買い目リストである必要があります。")
        return _error_result(budget_val, str(mode), errors)

    parsed_tickets: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_tickets, start=1):
        if not isinstance(item, dict):
            errors.append(f"tickets[{idx}] はオブジェクトである必要があります。")
            continue
        t_type = item.get("type")
        selection = item.get("selection")
        odds = item.get("odds")
        note = str(item.get("note", "") or "")
        raw_prob = item.get("est_prob")

        if not isinstance(t_type, str) or not t_type.strip():
            errors.append(f"tickets[{idx}].type（券種）が空です。")
        if not isinstance(selection, str) or not selection.strip():
            errors.append(f"tickets[{idx}].selection（買い目）が空です。")
        if not _is_valid_number(odds) or float(odds) <= 1.0:
            errors.append(f"tickets[{idx}].odds は 1.0 より大きい数値で指定してください。")

        est_prob: float | None = None
        if raw_prob is not None:
            if not _is_valid_number(raw_prob) or not (0.0 < float(raw_prob) < 1.0):
                errors.append(
                    f"tickets[{idx}].est_prob は 0 より大きく 1 未満の確率（小数）で指定してください。"
                )
            else:
                est_prob = float(raw_prob)

        parsed_tickets.append(
            {
                "type": str(t_type or "").strip(),
                "selection": str(selection or "").strip(),
                "odds": float(odds) if _is_valid_number(odds) else 0.0,
                "stake": item.get("stake"),
                "note": note.strip(),
                "est_prob": est_prob,
            }
        )

    if mode == "manual":
        for idx, t in enumerate(parsed_tickets, start=1):
            stake = t["stake"]
            if not _is_valid_int(stake) or stake <= 0:
                errors.append(
                    f"manual モードでは tickets[{idx}].stake に正の整数（円）が必要です。"
                )
            elif stake % 100 != 0:
                warnings.append(
                    f"買い目 {idx}（{t['type']} {t['selection']}）の投資額 {stake:,}円 は100円単位ではありません。"
                )
    elif mode in ("equal", "dutch") and budget_val > 0:
        min_required = 100 * len(parsed_tickets)
        if budget_val < min_required:
            errors.append(
                f"予算 {budget_val:,}円 に対して買い目点数 {len(parsed_tickets)}点 は多すぎます（最低 {min_required:,}円 必要）。"
            )
    elif mode == "kelly":
        missing_prob = [
            idx for idx, t in enumerate(parsed_tickets, start=1) if t["est_prob"] is None
        ]
        if missing_prob:
            errors.append(
                f"kelly モードでは全買い目に est_prob (0<p<1) の指定が必要です（不足インデックス: {missing_prob}）。"
            )

    trifecta_count = sum(1 for t in parsed_tickets if t["type"] in TRIFECTA_TYPES)
    if must_have_trifecta and not (1 <= trifecta_count <= 2):
        errors.append(
            f"3連単の買い目点数は 1〜2 候補が必要です（現在: {trifecta_count}点）。"
        )

    if errors:
        return _error_result(budget_val, str(mode), errors, warnings)

    if mode == "manual":
        stakes = [int(t["stake"]) for t in parsed_tickets]
    elif mode == "equal":
        stakes = _allocate_equal(budget_val, len(parsed_tickets))
    elif mode == "dutch":
        stakes = _allocate_dutch(budget_val, [t["odds"] for t in parsed_tickets])
    else:
        stakes = _allocate_kelly(
            budget_val,
            [t["odds"] for t in parsed_tickets],
            [float(t["est_prob"]) for t in parsed_tickets],
            kelly_fraction=kelly_fraction_val,
        )

    total_stake = sum(stakes)
    remaining_budget = budget_val - total_stake
    if total_stake > budget_val:
        warnings.append(
            f"合計投資額（{total_stake:,}円）が予算（{budget_val:,}円）を {total_stake - budget_val:,}円 超過しています。"
        )
    if mode == "kelly" and total_stake == 0:
        warnings.append(
            "全買い目の期待値(EV)が 1.0 以下のため Kelly 配分は 0円（ケン／見送り推奨）となりました。"
        )

    ticket_results: list[TicketResult] = []
    torigami_labels: list[str] = []
    low_ev_labels: list[str] = []
    overconfidence_labels: list[str] = []
    prob_sum_by_type: dict[str, float] = {}
    for t, stake in zip(parsed_tickets, stakes):
        expected_return = round(stake * t["odds"])
        net_profit = expected_return - total_stake
        is_torigami = stake > 0 and expected_return < total_stake
        if is_torigami:
            torigami_labels.append(f"{t['type']} {t['selection']}（払戻 {expected_return:,}円 < 総投資 {total_stake:,}円）")

        payout_rate = JRA_PAYOUT_RATES.get(t["type"], 0.75)
        implied_prob = round(payout_rate / t["odds"], 4)
        ev: float | None = None
        edge: float | None = None
        kelly_full: float | None = None
        if t["est_prob"] is not None:
            p = float(t["est_prob"])
            ev = round(p * t["odds"], 3)
            edge = round(ev - 1.0, 3)
            kelly_full = round(max(0.0, (t["odds"] * p - 1.0) / (t["odds"] - 1.0)), 4)
            if ev < min_ev_val:
                low_ev_labels.append(f"{t['type']} {t['selection']} (EV={ev:.2f} < {min_ev_val:.2f})")
            if implied_prob > 0 and (p / implied_prob) >= 2.5:
                overconfidence_labels.append(
                    f"{t['type']} {t['selection']} (推定 {p * 100:.1f}% vs 市場 {implied_prob * 100:.1f}% = {p / implied_prob:.1f}倍)"
                )
            canon_type = EXCLUSIVE_BET_TYPE_CANONICAL.get(t["type"])
            if canon_type:
                prob_sum_by_type[canon_type] = prob_sum_by_type.get(canon_type, 0.0) + p

        ticket_results.append(
            TicketResult(
                type=t["type"],
                selection=t["selection"],
                odds=t["odds"],
                stake=stake,
                expected_return=expected_return,
                net_profit=net_profit,
                is_torigami=is_torigami,
                note=t["note"],
                est_prob=t["est_prob"],
                implied_prob=implied_prob,
                ev=ev,
                edge=edge,
                kelly_fraction_full=kelly_full,
            )
        )

    active_tickets = [r for r in ticket_results if r.stake > 0] or ticket_results
    synthetic_odds = round(1.0 / sum(1.0 / r.odds for r in active_tickets), 2)
    is_synthetic_torigami = synthetic_odds < 1.0
    has_any_torigami = any(r.is_torigami for r in ticket_results)

    if is_synthetic_torigami:
        warnings.append(
            f"合成オッズが {synthetic_odds:.2f}倍（1.0倍未満）です。単発的中ベースでは期待回収が投資額を下回るトリガミ状態のため、点数削減またはオッズ妙味のある買い目への見直しを推奨します。"
        )
    if torigami_labels:
        warnings.append(
            "単発的中時にトリガミとなる買い目があります: " + " / ".join(torigami_labels)
        )
    if low_ev_labels:
        warnings.append("期待値(EV)基準未達の買い目があります: " + " / ".join(low_ev_labels))
    for canon_type, p_sum in sorted(prob_sum_by_type.items()):
        if p_sum > 1.0001:
            warnings.append(
                f"排他券種「{canon_type}」の推定確率合計が {p_sum * 100:.1f}%（100%超）です。確率設定を見直してください。"
            )
    if overconfidence_labels:
        warnings.append(
            "オーバーコンフィデンス注意（市場インプライド確率の2.5倍以上）: " + " / ".join(overconfidence_labels)
        )

    if any(r.type in MULTI_HIT_TYPES for r in ticket_results):
        warnings.append(
            "注記: ワイド・複勝など複数的中し得る券種が含まれています。上記は「各買い目が単発的中した場合」の基準値です。"
        )

    # Detect intentionally permitted 3連複 x 3連単 same-3-horse overlaps.
    trio_sets: dict[tuple[int, ...], list[str]] = {}
    trifecta_sets: dict[tuple[int, ...], list[str]] = {}
    for r in ticket_results:
        parsed_set = _normalize_selection_set(r.type, r.selection)
        if parsed_set is None:
            continue
        kind, key_tuple = parsed_set
        if kind == "3連複":
            trio_sets.setdefault(key_tuple, []).append(r.selection)
        else:
            trifecta_sets.setdefault(key_tuple, []).append(r.selection)

    trio_trifecta_overlaps: list[dict[str, Any]] = []
    for horse_set, trio_sels in sorted(trio_sets.items()):
        if horse_set in trifecta_sets:
            trio_trifecta_overlaps.append(
                {
                    "horses": list(horse_set),
                    "trio": trio_sels,
                    "trifecta": trifecta_sets[horse_set],
                }
            )
    if trio_trifecta_overlaps:
        overlap_desc = ", ".join(
            f"{ov['trio'][0]} & {','.join(ov['trifecta'])}" for ov in trio_trifecta_overlaps
        )
        notes.append(
            f"3連複×3連単の同一3頭重複を許容（ダブル払戻上乗せ設計）: {overlap_desc}"
        )

    portfolio_expected_return: int | None = None
    portfolio_ev: float | None = None
    if total_stake > 0 and all(r.est_prob is not None for r in ticket_results):
        exp_ret = sum(r.stake * float(r.est_prob) * r.odds for r in ticket_results)
        portfolio_expected_return = round(exp_ret)
        portfolio_ev = round(exp_ret / total_stake, 3)

    positive_stake_tickets = [r for r in ticket_results if r.stake > 0]
    min_hit_return = min((r.expected_return for r in positive_stake_tickets), default=None)
    max_hit_return = max((r.expected_return for r in positive_stake_tickets), default=None)

    budget_ok = (total_stake <= budget_val) and (len(errors) == 0)
    return {
        "budget": budget_val,
        "allocation_mode": mode,
        "kelly_fraction": kelly_fraction_val if mode == "kelly" else None,
        "total_stake": total_stake,
        "remaining_budget": remaining_budget,
        "budget_ok": budget_ok,
        "synthetic_odds": synthetic_odds,
        "is_synthetic_torigami": is_synthetic_torigami,
        "has_any_torigami": has_any_torigami,
        "min_hit_return": min_hit_return,
        "max_hit_return": max_hit_return,
        "trifecta_count": trifecta_count,
        "trio_trifecta_overlaps": trio_trifecta_overlaps,
        "portfolio_expected_return": portfolio_expected_return,
        "portfolio_ev": portfolio_ev,
        "tickets": [asdict(r) for r in ticket_results],
        "notes": notes,
        "warnings": warnings,
        "errors": errors,
    }


def _error_result(
    budget: int,
    mode: str,
    errors: list[str],
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "budget": budget,
        "allocation_mode": mode,
        "kelly_fraction": None,
        "total_stake": 0,
        "remaining_budget": budget,
        "budget_ok": False,
        "synthetic_odds": 0.0,
        "is_synthetic_torigami": False,
        "has_any_torigami": False,
        "min_hit_return": None,
        "max_hit_return": None,
        "trifecta_count": 0,
        "trio_trifecta_overlaps": [],
        "portfolio_expected_return": None,
        "portfolio_ev": None,
        "tickets": [],
        "notes": [],
        "warnings": warnings or [],
        "errors": errors,
    }


def format_markdown(result: dict[str, Any]) -> str:
    """Render evaluation output as a concise Japanese Markdown summary and table."""
    lines: list[str] = []
    if result["errors"]:
        lines.append("### 買い目検証エラー")
        for err in result["errors"]:
            lines.append(f"- [エラー] {err}")
        if result["warnings"]:
            for warn in result["warnings"]:
                lines.append(f"- [注意] {warn}")
        return "\n".join(lines)

    has_probs = any(t.get("est_prob") is not None for t in result["tickets"])
    if has_probs:
        lines.append(
            "| 券種 | 買い目 | 想定オッズ | 投資額 | 想定払戻 | 収支(単発的中時) | 判定 | 推定確率 | EV | 狙い |"
        )
        lines.append("|---|---|---:|---:|---:|---:|---|---:|---:|---|")
    else:
        lines.append(
            "| 券種 | 買い目 | 想定オッズ | 投資額 | 想定払戻 | 収支(単発的中時) | 判定 | 狙い |"
        )
        lines.append("|---|---|---:|---:|---:|---:|---|---|")

    for t in result["tickets"]:
        judge = "トリガミ注意" if t["is_torigami"] else "OK"
        sign = "+" if t["net_profit"] >= 0 else ""
        note = t["note"] or "-"
        if has_probs:
            p_str = f"{t['est_prob'] * 100:.1f}%" if t.get("est_prob") is not None else "-"
            ev_str = f"{t['ev']:.2f}" if t.get("ev") is not None else "-"
            lines.append(
                f"| {t['type']} | {t['selection']} | {t['odds']:.1f}倍 | "
                f"{t['stake']:,}円 | {t['expected_return']:,}円 | "
                f"{sign}{t['net_profit']:,}円 | {judge} | {p_str} | {ev_str} | {note} |"
            )
        else:
            lines.append(
                f"| {t['type']} | {t['selection']} | {t['odds']:.1f}倍 | "
                f"{t['stake']:,}円 | {t['expected_return']:,}円 | "
                f"{sign}{t['net_profit']:,}円 | {judge} | {note} |"
            )

    budget_status = "OK（予算内）" if result["budget_ok"] else "NG（予算超過）"
    lines.append("")
    lines.append(
        f"- **合計投資額 / 予算**: {result['total_stake']:,}円 / {result['budget']:,}円（{budget_status}）"
    )
    lines.append(f"- **残額**: {result['remaining_budget']:,}円")
    lines.append(
        f"- **合成オッズ**: {result['synthetic_odds']:.2f}倍"
        + ("（トリガミ水準）" if result["is_synthetic_torigami"] else "（1.0倍以上）")
    )
    mode_label = f"`{result['allocation_mode']}`"
    if result.get("kelly_fraction") is not None:
        mode_label += f" (fraction={result['kelly_fraction']:.2f})"
    lines.append(f"- **配分モード**: {mode_label}")
    if result.get("portfolio_ev") is not None:
        lines.append(
            f"- **ポートフォリオ期待値 (EV)**: `{result['portfolio_ev']:.2f}`（期待回収額 {result['portfolio_expected_return']:,}円）"
        )
    if result.get("min_hit_return") is not None and result.get("max_hit_return") is not None:
        lines.append(
            f"- **単発的中時払戻レンジ**: {result['min_hit_return']:,}円 〜 {result['max_hit_return']:,}円"
        )
    if result.get("trifecta_count", 0) > 0:
        lines.append(f"- **3連単候補点数**: {result['trifecta_count']}点")

    for info in result.get("notes") or []:
        lines.append(f"- **設計補足**: {info}")

    if result["warnings"]:
        lines.append("- **警告・補足一覧**:")
        for warn in result["warnings"]:
            lines.append(f"  - {warn}")
    else:
        lines.append("- **警告一覧**: なし")

    return "\n".join(lines)


def _load_input(input_json: str | None, use_stdin: bool) -> dict[str, Any]:
    if use_stdin:
        raw = sys.stdin.read()
        return json.loads(raw)
    assert input_json is not None
    candidate_path = Path(input_json)
    if candidate_path.is_file():
        raw = candidate_path.read_text(encoding="utf-8")
    else:
        raw = input_json
    return json.loads(raw)


def main(argv: list[str] | None = None) -> int:
    _configure_utf8()
    parser = argparse.ArgumentParser(
        description="競馬買い目の資金配分・合成オッズ・トリガミ検証ツール"
    )
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument(
        "--input-json",
        help="入力JSONファイルのパス、またはJSON文字列",
    )
    source_group.add_argument(
        "--stdin",
        action="store_true",
        help="標準入力からJSONを読み込む",
    )
    parser.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="出力形式 (デフォルト: json)",
    )
    parser.add_argument(
        "--require-trifecta",
        action="store_true",
        help="3連単（1〜2候補）が含まれていない場合にエラーとする",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="budget_ok が False またはエラーがある場合に終了コード 1 を返す",
    )

    args = parser.parse_args(argv)
    try:
        plan = _load_input(args.input_json, args.stdin)
    except (OSError, json.JSONDecodeError) as exc:
        err_res = _error_result(0, "manual", [f"JSON読み込みエラー: {exc}"])
        if args.format == "markdown":
            print(format_markdown(err_res))
        else:
            print(json.dumps(err_res, ensure_ascii=False, indent=2))
        return 1

    result = evaluate_bet_plan(
        plan,
        require_trifecta=True if args.require_trifecta else None,
    )
    if args.format == "markdown":
        print(format_markdown(result))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))

    if args.strict and (not result["budget_ok"] or result["errors"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
