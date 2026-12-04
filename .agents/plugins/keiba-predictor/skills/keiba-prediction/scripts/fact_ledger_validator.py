#!/usr/bin/env python3
"""Deterministic validator and sanitizer for Stage 1.5 race fact ledgers."""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import re
import sys
from typing import Any

VALID_STATUSES = frozenset({"verified", "corrected", "unverified", "rejected"})
VALID_SOURCE_TIERS = frozenset({"primary", "secondary", "unverified"})

HEDGING_PATTERN = re.compile(
    r"(程度|付近|おそらく|と思われる|と思われ|記憶|推測|多分|たぶん|くらい|ぐらい|不明|[？?]|(?<![一-龥])約|約(?=\s*[\d０-９一二三四五六七八九十]))"
)
YEAR_PREFIX_PATTERN = re.compile(r"^(20\d{2})\b")
YEAR_MENTION_PATTERN = re.compile(r"(20\d{2})年")


def _configure_utf8() -> None:
    """Ensure stdout and stderr emit UTF-8 on Windows consoles."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except OSError:
                pass


def _normalize_horse_name(name: str) -> str:
    return re.sub(r"[\s　・]+", "", name.strip())


def _is_https_url(url: Any) -> bool:
    return isinstance(url, str) and url.strip().lower().startswith("https://")


def _validate_claim(
    location: str,
    claim: Any,
    errors: list[str],
    warnings: list[str],
    audit_downgrades: list[dict[str, str]],
    sanitize: bool,
    target_year: int | None = None,
    check_stale_year_in_quote: bool = False,
) -> dict[str, int]:
    """Validate a single fact claim dict and optionally sanitize invalid claims."""
    counts = {"verified": 0, "corrected": 0, "unverified": 0, "rejected": 0}
    if not isinstance(claim, dict):
        errors.append(f"{location}: ファクト項目はオブジェクトである必要があります。")
        return counts

    status = claim.get("status", "unverified")
    source_tier = claim.get("source_tier", "unverified")
    value = claim.get("value")
    source_url = claim.get("source_url", "")
    evidence_quote = claim.get("evidence_quote", "")

    if status not in VALID_STATUSES:
        errors.append(f"{location}: 不正な status '{status}' です。")
    if source_tier not in VALID_SOURCE_TIERS:
        errors.append(f"{location}: 不正な source_tier '{source_tier}' です。")

    if status in ("verified", "corrected"):
        claim_errors: list[str] = []
        val_str = "" if value is None else str(value).strip()
        if not val_str or val_str == "未確認":
            claim_errors.append("value が空または '未確認' です。")
        if not _is_https_url(source_url):
            claim_errors.append("source_url に有効な https:// URL がありません。")
        quote_str = "" if evidence_quote is None else str(evidence_quote).strip()
        if len(quote_str) < 4:
            claim_errors.append("evidence_quote（出典抜粋4文字以上）が不足しています。")

        if val_str and HEDGING_PATTERN.search(val_str):
            m = HEDGING_PATTERN.search(val_str)
            assert m is not None
            claim_errors.append(
                f"hedging_detected: 曖昧表現 '{m.group(1)}' を含んでいます（'{val_str}'）。"
            )

        if check_stale_year_in_quote and target_year is not None and quote_str:
            years_found = [int(y) for y in YEAR_MENTION_PATTERN.findall(quote_str)]
            if years_found and target_year not in years_found:
                warnings.append(
                    f"{location}: 出典抜粋内の年表記 {years_found} が target_year={target_year} と一致しません。"
                )

        if claim_errors:
            for msg in claim_errors:
                errors.append(f"{location}: {msg}")
            if sanitize:
                audit_downgrades.append(
                    {
                        "location": location,
                        "original_value": val_str or "(空)",
                        "reason": " / ".join(claim_errors),
                        "new_value": "未確認",
                    }
                )
                claim["value"] = "未確認"
                claim["status"] = "rejected"
                claim["source_tier"] = "unverified"
                counts["rejected"] += 1
            else:
                counts[status] += 1
        else:
            counts[status] += 1
    elif status == "rejected":
        if sanitize and str(value or "").strip() != "未確認":
            audit_downgrades.append(
                {
                    "location": location,
                    "original_value": str(value),
                    "reason": "status が rejected のため値を '未確認' に正規化",
                    "new_value": "未確認",
                }
            )
            claim["value"] = "未確認"
        counts["rejected"] += 1
    else:
        counts["unverified"] += 1

    return counts


def validate_fact_ledger(
    ledger: dict[str, Any], sanitize: bool = False
) -> dict[str, Any]:
    """Validate a race fact ledger and return summary metrics and optional sanitized ledger."""
    errors: list[str] = []
    warnings: list[str] = []
    audit_downgrades: list[dict[str, str]] = []
    totals = {"verified": 0, "corrected": 0, "unverified": 0, "rejected": 0}

    if not isinstance(ledger, dict):
        return {
            "valid": False,
            "verified_count": 0,
            "corrected_count": 0,
            "unverified_count": 0,
            "rejected_count": 0,
            "errors": ["入力JSONのルートはオブジェクトである必要があります。"],
            "warnings": [],
            "audit_downgrades": [],
        }

    working = copy.deepcopy(ledger) if sanitize else ledger

    target_year_raw = working.get("target_year")
    target_year: int | None = None
    if target_year_raw is not None:
        if isinstance(target_year_raw, int) and not isinstance(target_year_raw, bool):
            target_year = target_year_raw
        else:
            errors.append("target_year は整数で指定してください。")

    race = working.get("race")
    if not isinstance(race, dict) or not race:
        errors.append("race セクション（name/date/venue/distance等）が必要です。")
    else:
        for field_name, claim in race.items():
            c = _validate_claim(
                f"race.{field_name}",
                claim,
                errors,
                warnings,
                audit_downgrades,
                sanitize=sanitize,
                target_year=target_year,
                check_stale_year_in_quote=True,
            )
            for k, v in c.items():
                totals[k] += v

        date_claim = race.get("date")
        if isinstance(date_claim, dict) and target_year is not None:
            date_val = str(date_claim.get("value", "")).strip()
            m_year = YEAR_PREFIX_PATTERN.match(date_val)
            if m_year and int(m_year.group(1)) != target_year:
                errors.append(
                    f"year_mismatch: race.date '{date_val}' の年が target_year={target_year} と一致しません。"
                )

    weather_track = working.get("weather_track", [])
    if not isinstance(weather_track, list):
        errors.append("weather_track はリストである必要があります。")
    else:
        for idx, item in enumerate(weather_track, start=1):
            field_label = (
                item.get("field", f"item_{idx}") if isinstance(item, dict) else f"item_{idx}"
            )
            c = _validate_claim(
                f"weather_track.{field_label}",
                item,
                errors,
                warnings,
                audit_downgrades,
                sanitize=sanitize,
                target_year=target_year,
                check_stale_year_in_quote=True,
            )
            for k, v in c.items():
                totals[k] += v

    horses = working.get("horses", [])
    if not isinstance(horses, list):
        errors.append("horses はリストである必要があります。")
    else:
        seen_numbers: set[int] = set()
        seen_names: set[str] = set()
        for idx, horse in enumerate(horses, start=1):
            if not isinstance(horse, dict):
                errors.append(f"horses[{idx}] はオブジェクトである必要があります。")
                continue

            h_no = horse.get("horse_no")
            p_no = horse.get("post_no")
            h_name = str(horse.get("name", "") or "").strip()

            if not h_name:
                errors.append(f"horses[{idx}].name（馬名）が空です。")
            else:
                norm = _normalize_horse_name(h_name)
                if norm in seen_names:
                    errors.append(f"duplicate_horse_name: 馬名 '{h_name}' が重複しています。")
                seen_names.add(norm)

            if h_no is not None:
                if not isinstance(h_no, int) or isinstance(h_no, bool) or h_no <= 0:
                    errors.append(f"horses[{idx}] ({h_name}): horse_no '{h_no}' は正の整数が必要です。")
                elif h_no in seen_numbers:
                    errors.append(f"duplicate_horse_no: 馬番 {h_no} が重複しています。")
                else:
                    seen_numbers.add(h_no)

            if p_no is not None:
                if not isinstance(p_no, int) or isinstance(p_no, bool) or p_no <= 0 or p_no > 8:
                    errors.append(f"horses[{idx}] ({h_name}): post_no '{p_no}' は1〜8の整数が必要です。")

            facts = horse.get("facts", {})
            if not isinstance(facts, dict):
                errors.append(f"horses[{idx}] ({h_name}): facts はオブジェクトである必要があります。")
                continue

            label_prefix = f"horse[{h_no or idx}:{h_name or '?'}]"
            for fact_key, claim in facts.items():
                c = _validate_claim(
                    f"{label_prefix}.{fact_key}",
                    claim,
                    errors,
                    warnings,
                    audit_downgrades,
                    sanitize=sanitize,
                    target_year=target_year,
                    check_stale_year_in_quote=False,
                )
                for k, v in c.items():
                    totals[k] += v

    result: dict[str, Any] = {
        "valid": len(errors) == 0,
        "verified_count": totals["verified"],
        "corrected_count": totals["corrected"],
        "unverified_count": totals["unverified"],
        "rejected_count": totals["rejected"],
        "errors": errors,
        "warnings": warnings,
        "audit_downgrades": audit_downgrades,
    }
    if sanitize:
        result["sanitized_ledger"] = working
    return result


def format_markdown(result: dict[str, Any]) -> str:
    """Format validation results as a concise Japanese Fact-Check Audit Summary."""
    status_label = "PASS（検証エラーなし）" if result["valid"] else "要確認（検証エラー／自動降格あり）"
    lines = [
        "### ファクト台帳 機械検証サマリー（fact_ledger_validator.py）",
        f"- **総合ステータス**: {status_label}",
        (
            f"- **検証件数**: 確認済(verified) `{result['verified_count']}` 件 / "
            f"修正済(corrected) `{result['corrected_count']}` 件 / "
            f"未確認(unverified) `{result['unverified_count']}` 件 / "
            f"却下・降格(rejected) `{result['rejected_count']}` 件"
        ),
    ]

    if result["audit_downgrades"]:
        lines.append("")
        lines.append("#### 自動降格ログ（`--sanitize` により `未確認` へ降格）")
        lines.append("| 項目 | 元の記述 | 降格理由 | 確定扱い |")
        lines.append("|---|---|---|---|")
        for d in result["audit_downgrades"]:
            lines.append(
                f"| `{d['location']}` | {d['original_value']} | {d['reason']} | `{d['new_value']}` |"
            )

    if result["errors"]:
        lines.append("")
        lines.append("#### 検出エラー一覧")
        for err in result["errors"]:
            lines.append(f"- [エラー] {err}")

    if result["warnings"]:
        lines.append("")
        lines.append("#### 注意・警告")
        for warn in result["warnings"]:
            lines.append(f"- [警告] {warn}")

    return "\n".join(lines)


def _load_input(input_json: str | None, use_stdin: bool) -> dict[str, Any]:
    if use_stdin:
        return json.loads(sys.stdin.read())
    assert input_json is not None
    candidate = Path(input_json)
    raw = candidate.read_text(encoding="utf-8") if candidate.is_file() else input_json
    return json.loads(raw)


def main(argv: list[str] | None = None) -> int:
    _configure_utf8()
    parser = argparse.ArgumentParser(
        description="Stage 1.5 レース調査ファクト台帳の根拠・曖昧表現・整合性バリデータ"
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument(
        "--input-json",
        help="入力JSONファイルのパス、またはJSON文字列",
    )
    src.add_argument(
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
        "--sanitize",
        action="store_true",
        help="根拠不備・曖昧表現を含む項目を自動的に '未確認' (status=rejected) へ降格した台帳を出力する",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="検証エラーが1件でもある場合に終了コード 1 を返す",
    )

    args = parser.parse_args(argv)
    try:
        ledger = _load_input(args.input_json, args.stdin)
    except (OSError, json.JSONDecodeError) as exc:
        err_res = {
            "valid": False,
            "verified_count": 0,
            "corrected_count": 0,
            "unverified_count": 0,
            "rejected_count": 0,
            "errors": [f"JSON読み込みエラー: {exc}"],
            "warnings": [],
            "audit_downgrades": [],
        }
        if args.format == "markdown":
            print(format_markdown(err_res))
        else:
            print(json.dumps(err_res, ensure_ascii=False, indent=2))
        return 1

    result = validate_fact_ledger(ledger, sanitize=args.sanitize)
    if args.format == "markdown":
        print(format_markdown(result))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))

    if args.strict and not result["valid"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
