#!/usr/bin/env python3
"""Deterministic bet stake allocation, synthetic odds, and torigami validator."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import sys
from typing import Any

VALID_MODES = ("manual", "equal", "dutch")
MULTI_HIT_TYPES = ("ワイド", "複勝")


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


def evaluate_bet_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """Validate a betting plan and compute stakes, synthetic odds, and warnings."""
    errors: list[str] = []
    warnings: list[str] = []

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

        if not isinstance(t_type, str) or not t_type.strip():
            errors.append(f"tickets[{idx}].type（券種）が空です。")
        if not isinstance(selection, str) or not selection.strip():
            errors.append(f"tickets[{idx}].selection（買い目）が空です。")
        if not _is_valid_number(odds) or float(odds) <= 1.0:
            errors.append(f"tickets[{idx}].odds は 1.0 より大きい数値で指定してください。")

        parsed_tickets.append(
            {
                "type": str(t_type or "").strip(),
                "selection": str(selection or "").strip(),
                "odds": float(odds) if _is_valid_number(odds) else 0.0,
                "stake": item.get("stake"),
                "note": note.strip(),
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

    if errors:
        return _error_result(budget_val, str(mode), errors, warnings)

    if mode == "manual":
        stakes = [int(t["stake"]) for t in parsed_tickets]
    elif mode == "equal":
        stakes = _allocate_equal(budget_val, len(parsed_tickets))
    else:
        stakes = _allocate_dutch(budget_val, [t["odds"] for t in parsed_tickets])

    total_stake = sum(stakes)
    remaining_budget = budget_val - total_stake
    if total_stake > budget_val:
        warnings.append(
            f"合計投資額（{total_stake:,}円）が予算（{budget_val:,}円）を {total_stake - budget_val:,}円 超過しています。"
        )

    ticket_results: list[TicketResult] = []
    torigami_labels: list[str] = []
    for t, stake in zip(parsed_tickets, stakes):
        expected_return = round(stake * t["odds"])
        net_profit = expected_return - total_stake
        is_torigami = expected_return < total_stake
        if is_torigami:
            torigami_labels.append(f"{t['type']} {t['selection']}（払戻 {expected_return:,}円 < 総投資 {total_stake:,}円）")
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
            )
        )

    synthetic_odds = round(1.0 / sum(1.0 / t["odds"] for t in parsed_tickets), 2)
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

    if any(r.type in MULTI_HIT_TYPES for r in ticket_results):
        warnings.append(
            "注記: ワイド・複勝など複数的中し得る券種が含まれています。上記は「各買い目が単発的中した場合」の基準値です。"
        )

    budget_ok = (total_stake <= budget_val) and (len(errors) == 0)
    return {
        "budget": budget_val,
        "allocation_mode": mode,
        "total_stake": total_stake,
        "remaining_budget": remaining_budget,
        "budget_ok": budget_ok,
        "synthetic_odds": synthetic_odds,
        "is_synthetic_torigami": is_synthetic_torigami,
        "has_any_torigami": has_any_torigami,
        "tickets": [asdict(r) for r in ticket_results],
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
        "total_stake": 0,
        "remaining_budget": budget,
        "budget_ok": False,
        "synthetic_odds": 0.0,
        "is_synthetic_torigami": False,
        "has_any_torigami": False,
        "tickets": [],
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

    lines.append(
        "| 券種 | 買い目 | 想定オッズ | 投資額 | 想定払戻 | 収支(単発的中時) | 判定 | 狙い |"
    )
    lines.append("|---|---|---:|---:|---:|---:|---|---|")
    for t in result["tickets"]:
        judge = "トリガミ注意" if t["is_torigami"] else "OK"
        sign = "+" if t["net_profit"] >= 0 else ""
        note = t["note"] or "-"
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
    lines.append(f"- **配分モード**: `{result['allocation_mode']}`")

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

    result = evaluate_bet_plan(plan)
    if args.format == "markdown":
        print(format_markdown(result))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))

    if args.strict and (not result["budget_ok"] or result["errors"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
