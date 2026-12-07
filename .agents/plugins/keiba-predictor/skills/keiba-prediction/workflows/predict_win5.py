"""Dynamic Antigravity workflow for high-speed, full-parity WIN5 prediction (up to 20 parallel Stage 2 specialists)."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

win5_query = args.get("win5_query", "").strip()
if not win5_query:
    raise ValueError("args['win5_query'] is required.")

target_date = args.get("target_date", "").strip()
budget = args.get("budget", 10000)
win5_style = args.get("win5_style", "balanced (的中率と期待値のバランス)")
extra_notes = args.get("extra_notes", "")
depth = str(args.get("depth", "full")).strip().lower()  # "full" (4x5=20 parallel) or "fast" (5 parallel)
worker_model = str(args.get("worker_model", "flash")).strip() or "flash"
include_earlier_races = bool(args.get("include_earlier_races", True))
use_self_fallback = bool(args.get("use_self_fallback", False))

ws_root = Path(WORKSPACES[0]) if WORKSPACES else Path.cwd()
plugin_root = ws_root / ".agents" / "plugins" / "keiba-predictor"
agents_dir = plugin_root / "agents"
scripts_dir = plugin_root / "skills" / "keiba-prediction" / "scripts"
win5_bundle_script = scripts_dir / "fetch_win5_bundle.py"
fetch_script = scripts_dir / "fetch_verified_source.py"
validator_script = scripts_dir / "fact_ledger_validator.py"
optimizer_script = scripts_dir / "win5_optimizer.py"
eval_script = scripts_dir / "evaluate_results.py"
win5_template = (
    plugin_root / "skills" / "keiba-prediction" / "references" / "win5_report_template.md"
)


def _strip_frontmatter(text: str) -> str:
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            return parts[2].strip()
    return text.strip()


def _agent_type(name: str) -> str:
    return "self" if use_self_fallback else name


def _agent_instructions(filename: str) -> str:
    if not use_self_fallback:
        return ""
    path = agents_dir / filename
    if path.is_file():
        return _strip_frontmatter(path.read_text(encoding="utf-8"))
    return ""


async def _run_win5_pipeline() -> None:
    phase("Stage 1a: WIN5全5レース決定論的一括取得（Python直接実行・8並列）")
    log(
        f"WIN5対象: {win5_query} / 日付: {target_date or '直近'} / 予算: {budget}円 / 深度: {depth} / 並列モデル: {worker_model}"
    )

    cmd = [
        sys.executable,
        "-X",
        "utf8",
        str(win5_bundle_script),
        "--workers",
        "8",
        "--format",
        "json",
    ]
    if target_date:
        cmd.extend(["--date", target_date])
    else:
        cmd.extend(["--idx", "0"])
    if include_earlier_races:
        cmd.append("--include-earlier-races")

    overview_md = ""
    leg_mds: list[str] = []
    total_entries = 0
    with tempfile.TemporaryDirectory() as split_tmp:
        cmd.extend(["--split-dir", split_tmp])
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)
        if proc.returncode != 0:
            raise RuntimeError(
                f"fetch_win5_bundle.py が失敗しました (exit={proc.returncode}): {proc.stderr.strip()}"
            )
        split_path = Path(split_tmp)
        overview_md = (split_path / "overview.md").read_text(encoding="utf-8")
        leg_mds = [
            (split_path / f"leg_{k}.md").read_text(encoding="utf-8") for k in range(1, 6)
        ]
        bundle_data = json.loads((split_path / "bundle.json").read_text(encoding="utf-8"))
        total_entries = sum(int(leg["race"].get("field_size", 0)) for leg in bundle_data.get("legs", []))

    log(f"Stage 1a 完了: 5レースの全定量バンドル＆分離台帳を生成しました（総出走頭数: {total_entries}頭）。")

    if total_entries == 0:
        phase("出馬表未確定ガード: 早期終了")
        log("全5レースの出馬表（確定出走馬）がまだ公開されていないため、Stage 2並列分析をスキップして確認事項のみ報告します。")
        unconfirmed_report = await agent(
            prompt=f"""対象WIN5（{win5_query}）について `fetch_win5_bundle.py` を実行したところ、対象5レースの名称・開催情報は確認できましたが、全レースとも出馬表（確定出走馬）がまだ未確定（0頭）でした。
架空の出走馬や買い目は絶対に作らず、以下の確定サマリーと「なぜ現時点で買い目を組めないか（枠順/出馬表未確定）」「いつ頃確定するか」、および末尾の免責事項のみを簡潔にまとめて出力してください（`win5_optimizer.py` と `evaluate_results.py` は実行不要です）。

{overview_md}
""",
            schema={"type": "string"},
            role="出馬表未確定レポート",
            type_name=_agent_type("keiba-win5-strategist"),
        )
        print(unconfirmed_report)
        return

    phase("Stage 1b: 5レース並列・定性情報補足（血統・調教・馬具・コメント）")
    research_extra = _agent_instructions("keiba-researcher.md")
    research_role_block = f"\n## 役割定義\n{research_extra}\n" if research_extra else ""

    def _build_leg_qual_prompt(leg_idx: int) -> str:
        leg_no = leg_idx + 1
        return f"""あなたは **WIN{leg_no} のみ**を担当する定性情報リサーチャーです。
数値・過去戦績・当日バイアス・天気・公式オッズはすでに Python で一次取得済みのため、**再検索せず**、以下の4点だけ `search_web`（および必要時 `{fetch_script}`）で手早く補足し、**250〜400語以内＋出典URL**で簡潔に返してください。

1. 主要馬の血統（父・母父）
2. 最終追い切りタイム・状態コメント
3. 馬具変更（ブリンカー等）・乗り替わり・陣営の勝負気配コメント
4. コース替わり（A/B/C/D）や JRA公式クッション値・含水率

## 厳守事項
- 曖昧表現（「〜程度」「〜付近」「約〜」）禁止。未確認項目は必ず `未確認` とする。
- WIN{leg_no} 以外のレース情報は調べないこと。
{research_role_block}
## WIN{leg_no} 機械確定データ
{leg_mds[leg_idx]}
"""

    qual_supplements = await parallel(
        list(range(5)),
        lambda idx: agent(
            prompt=_build_leg_qual_prompt(idx),
            schema={"type": "string"},
            role=f"WIN{idx+1} 定性補足",
            type_name=_agent_type("keiba-researcher"),
            model=worker_model,
        ),
    )
    log("Stage 1b 完了: 5レース分の定性補足を並列取得しました。")

    phase("Stage 1.5: 5レース並列・独立ファクトチェック＆台帳サニタイズ")
    checker_extra = _agent_instructions("keiba-fact-checker.md")
    checker_role_block = f"\n## 役割定義\n{checker_extra}\n" if checker_extra else ""

    def _build_leg_checker_prompt(leg_idx: int) -> str:
        leg_no = leg_idx + 1
        return f"""あなたは **WIN{leg_no} 専任**の独立ファクトチェッカー（Stage 1.5）です。
Stage 1a の機械確定データと Stage 1b の定性補足を照合し、定性情報（血統・調教・馬具等）の曖昧表現や未裏付け事項を `未確認` へ降格させて、**「第1部：WIN{leg_no}確定ファクト台帳（verified_leg_brief）」**と**「第2部：監査ログ要旨」**を簡潔に出力してください。

## 必須手順
1. 定性補足内の曖昧表記・URL欠落・年不一致をチェックし、必要に応じて `{validator_script} --stdin --sanitize --format markdown` を実行すること。
2. Stage 1a の機械確定表（全出走馬・勝率・善戦差・PCI・オッズ）はそのまま正確に残し、後続 Stage 2（4専門パネル）がそのまま分析に使える完結台帳として整形すること。
{checker_role_block}
## WIN{leg_no} Stage 1a 機械確定データ
{leg_mds[leg_idx]}

## WIN{leg_no} Stage 1b 定性補足
{qual_supplements[leg_idx]}
"""

    verified_legs = await parallel(
        list(range(5)),
        lambda idx: agent(
            prompt=_build_leg_checker_prompt(idx),
            schema={"type": "string"},
            role=f"WIN{idx+1} 台帳監査",
            type_name=_agent_type("keiba-fact-checker"),
            model=worker_model,
        ),
    )
    log("Stage 1.5 完了: 5レース独立の確定ファクト台帳を生成しました。")

    if depth == "fast":
        phase("Stage 2 (fast): 対象5レース並列・1着勝率分析（5体並列・台帳ロック）")

        def _build_fast_leg_prompt(leg_idx: int) -> str:
            leg_no = leg_idx + 1
            return f"""あなたは WIN{leg_no} 専任の1着勝率アナリストです（台帳ロック・外部検索禁止）。
以下の確定台帳**のみ**から、WIN{leg_no} で「どの馬が1着を取り切るか」を分析し、上位5〜8頭の定量勝率表（`| 馬番 | 馬名 | 単勝 | 市場勝率 | 推定1着勝率 | 総合スコア(0-100) | 根拠・死角 |`）を簡潔に出力してください。

## WIN{leg_no} 確定ファクト台帳
{verified_legs[leg_idx]}
"""

        fast_reports = await parallel(
            list(range(5)),
            lambda idx: agent(
                prompt=_build_fast_leg_prompt(idx),
                schema={"type": "string"},
                role=f"WIN{idx+1} 1着分析",
                type_name=_agent_type("keiba-form-jockey-training"),
                model=worker_model,
            ),
        )
        stage2_sections = [
            f"### [Stage 2 - WIN{idx+1} 高速統合分析]\n{rep}"
            for idx, rep in enumerate(fast_reports)
        ]
        log("Stage 2 (fast) 完了: 5レース分析が出揃いました。")
    else:
        phase("Stage 2 (full): 4専門 × 5レース ＝ 20体同時並列分析（単一レース完全同等・台帳ロック）")

        specialists = [
            (
                "pace",
                "keiba-pace-analyst",
                "keiba-pace-analyst.md",
                "展開・ペース(PCI)分析",
                "脚質分布、隊列、PCI・4角比率・当日先行バイアスから1着を勝ち切る展開利と不利を分析",
            ),
            (
                "weather",
                "keiba-weather-track-pedigree",
                "keiba-weather-track-pedigree.md",
                "場別/距離別・馬場・血統分析",
                "開催場別・距離別・道悪実績と血統（父/母父）・トラックバイアス・馬場変化適性を分析",
            ),
            (
                "form",
                "keiba-form-jockey-training",
                "keiba-form-jockey-training.md",
                "能力・善戦差・調教・騎手分析",
                "通算勝率と善戦差、平均着差、隠れ好走、ローテ・調教・騎手・斤量差から1着勝ち切り力を査定",
            ),
            (
                "odds",
                "keiba-odds-value-critic",
                "keiba-odds-value-critic.md",
                "オッズ期待値・反証批評",
                "市場勝率との乖離(Overlay)、過剰人気馬の1着死角（敗戦シナリオ）、1着穴馬を提示",
            ),
        ]

        tasks = [(leg_idx, spec) for leg_idx in range(5) for spec in specialists]

        def _build_full_specialist_prompt(leg_idx: int, spec: tuple[str, str, str, str, str]) -> str:
            _, _, fname, title, job_desc = spec
            leg_no = leg_idx + 1
            extra = _agent_instructions(fname)
            role_block = f"\n## 役割定義\n{extra}\n" if extra else ""
            return f"""あなたは **WIN{leg_no}** の「{title}」専任アナリストです。
以下の **WIN{leg_no} 確定ファクト台帳のみ**を根拠に分析してください（他レースは不要、検索・記憶補完禁止）。

## ミッション（高速・高密度出力）
- 観点：{job_desc}
- **WIN5特化**：3着内狙いではなく「1着を勝ち切る確率・適性・死角」にフォーカスすること。
- **出力は要点を箇条書きで簡潔（300〜450文字以内）**にまとめ、末尾に必ず担当観点の**定量スコア表（主要上位6〜10頭：`馬番 | 馬名 | スコア(0-100) | 1行根拠`）**を出力すること。
{role_block}
## WIN{leg_no} 確定ファクト台帳
{verified_legs[leg_idx]}
"""

        results_20 = await parallel(
            tasks,
            lambda t: agent(
                prompt=_build_full_specialist_prompt(t[0], t[1]),
                schema={"type": "string"},
                role=f"WIN{t[0]+1} {t[1][3]}",
                type_name=_agent_type(t[1][1]),
                model=worker_model,
            ),
        )

        stage2_sections = []
        for leg_idx in range(5):
            base = leg_idx * 4
            block = "\n\n".join(
                [
                    f"### [Stage 2 - WIN{leg_idx+1}] 4専門パネル分析",
                    f"#### ① 展開・ペース\n{results_20[base]}",
                    f"#### ② 場・馬場・血統\n{results_20[base + 1]}",
                    f"#### ③ 能力・調教・騎手\n{results_20[base + 2]}",
                    f"#### ④ 期待値・反証\n{results_20[base + 3]}",
                ]
            )
            stage2_sections.append(block)
        log("Stage 2 (full) 完了: 全5レース×4専門（20体）の並列分析が出揃いました。")

    phase("Stage 3: WIN5組合せ最適化・資金配分＆履歴記録（フル推論）")
    strategist_extra = _agent_instructions("keiba-win5-strategist.md")
    strategist_role_block = f"\n## 役割定義\n{strategist_extra}\n" if strategist_extra else ""

    verified_joined = "\n\n---\n\n".join(
        f"### [Stage 1.5 - WIN{idx+1} 台帳]\n{vb}" for idx, vb in enumerate(verified_legs)
    )
    stage2_joined = "\n\n---\n\n".join(stage2_sections)

    strategist_prompt = f"""あなたは WIN5 専任チーフストラテジスト（Stage 3）です。
全5レース分の確定ファクト台帳と Stage 2 の専門パネル分析を統合し、予算 `{budget}円` 以内で最適化した WIN5 推奨フォーメーションと最終レポートを作成してください。

## ユーザー指定条件
- WIN5依頼: {win5_query}
- 投資予算上限: {budget}円
- 戦略スタイル: {win5_style}
- 分析深度: {depth}
- 補足条件: {extra_notes or "なし"}

## 必須実行手順
1. `read_file` でテンプレート `{win5_template}` を確認し、7セクション構成でレポートを作成すること。
2. 各レースごとに4専門の定量スコア統合・パネル間反証調停を行って `est_win_prob` と `win_odds` を確定し、必ず `run_command` で以下を実行して組合せ点数・予算内整合性・期待値(EV)・推定払戻レンジ・トリガミ組合せ数を決定論的に検証すること：
   `python -X utf8 "{optimizer_script}" --stdin --format markdown --strict`
3. 確定開催日（`target_date` が確定済み）で買い目を構築した場合は、必ず `evaluate_results.py win5-record --stdin` で `history/win5_predictions.jsonl` へ保存すること：
   `python -X utf8 "{eval_script}" win5-record --stdin`
4. 未確定開催や出走馬未決定の場合は、捏造せず確認範囲と未確認事項を誠実に報告し、免責事項を付すこと。
{strategist_role_block}
---
### WIN5 全体サマリー＆混戦度一覧 (overview.md)
{overview_md}

---
{verified_joined}

---
{stage2_joined}
"""

    final_win5_report = await agent(
        prompt=strategist_prompt,
        schema={"type": "string"},
        role="WIN5組合せ最適化＆統括",
        type_name=_agent_type("keiba-win5-strategist"),
    )
    log("Stage 3 完了: WIN5 最終予想レポートを生成しました。")
    print(final_win5_report)


await _run_win5_pipeline()
