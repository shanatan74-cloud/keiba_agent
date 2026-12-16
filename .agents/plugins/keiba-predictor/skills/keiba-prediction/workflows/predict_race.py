"""Dynamic Antigravity workflow for 4-stage anti-hallucination horse race prediction."""

from pathlib import Path
import subprocess
import sys

race_query = args.get("race_query", "").strip()
if not race_query:
    raise ValueError("args['race_query'] is required.")

race_id = str(args.get("race_id", "") or "").strip()
budget = args.get("budget", 10000)
bet_preferences = args.get("bet_preferences", "おまかせ（期待値重視）")
extra_notes = args.get("extra_notes", "")
worker_model = str(args.get("worker_model", "flash")).strip() or "flash"
use_self_fallback = bool(args.get("use_self_fallback", False))

ws_root = Path(WORKSPACES[0]) if WORKSPACES else Path.cwd()
plugin_root = ws_root / ".agents" / "plugins" / "keiba-predictor"
agents_dir = plugin_root / "agents"
scripts_dir = plugin_root / "skills" / "keiba-prediction" / "scripts"
fetch_script = scripts_dir / "fetch_verified_source.py"
bundle_script = scripts_dir / "fetch_race_bundle.py"
validator_script = scripts_dir / "fact_ledger_validator.py"
calc_script = scripts_dir / "bet_calculator.py"
eval_script = scripts_dir / "evaluate_results.py"
report_template = (
    plugin_root / "skills" / "keiba-prediction" / "references" / "report_template.md"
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


phase("Stage 1: レース・天候・馬場リサーチ")
log(f"対象: {race_query} / race_id: {race_id or '自動探索'} / 予算: {budget}円 / 希望券種: {bet_preferences} / 並列モデル: {worker_model}")

direct_bundle_md = ""
if race_id:
    b_proc = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(bundle_script),
            "--race-id",
            race_id,
            "--include-odds",
            "--include-earlier-races",
            "--format",
            "markdown",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if b_proc.returncode == 0 and b_proc.stdout.strip():
        direct_bundle_md = b_proc.stdout.strip()
        log("Stage 1a 完了: fetch_race_bundle.py で全定量データをPython直接取得しました。")

research_extra = _agent_instructions("keiba-researcher.md")
research_role_block = f"\n## 役割定義\n{research_extra}\n" if research_extra else ""
bundle_context_block = (
    f"\n## Python直接取得済みデータ（再取得不要・定性補足のみ実施）\n{direct_bundle_md}\n"
    if direct_bundle_md
    else ""
)
research_prompt = f"""対象レースのリサーチと気象・馬場コンディション収集を実施してください。

## ユーザー指定条件
- 対象レース・質問: {race_query}
- 予算目安: {budget}円
- 希望券種・スタンス: {bet_preferences}
- 補足条件: {extra_notes or "なし"}

## 指示
1. {'すでに下記に `fetch_race_bundle.py` の機械確定データが取得済みのため再実行せず、' if direct_bundle_md else 'まず `search_web` 等で対象レースの netkeiba 12桁 `race_id` を特定し、最優先で決定論的バッチ取得ツール（`python -X utf8 "' + str(bundle_script) + '" --race-id <race_id> --include-odds --include-earlier-races --format markdown`）を実行して全定量データを取得した上で、'}`search_web` と `{fetch_script}` で定性情報（血統・父/母父、追い切りタイム/評価、馬具変更、陣営コメント、JRA公式クッション値/含水率、コース替わり）を補足収集してください（地方等でバッチ未対応時は `{fetch_script}` ＋ `search_web` で収集）。
2. 「〜程度」「〜付近」「おそらく」「約〜」などの曖昧な丸め表現は禁止です。確認できない項目は推測せず必ず「未確認」とし、すべての事実に出典URLと短い根拠抜粋を添えて `raw_race_brief` を返してください。
{research_role_block}{bundle_context_block}"""

raw_race_brief = await agent(
    prompt=research_prompt,
    schema={"type": "string"},
    role="リサーチ＆気象・馬場収集",
    type_name=_agent_type("keiba-researcher"),
    model=worker_model,
)
if direct_bundle_md:
    raw_race_brief = f"{direct_bundle_md}\n\n---\n\n### Stage 1b 定性補足ブリーフ\n{raw_race_brief}"
log("Stage 1 完了: raw_race_brief を取得しました。")

phase("Stage 1.5: 独立ファクトチェック＆ダブルチェック監査")
checker_extra = _agent_instructions("keiba-fact-checker.md")
checker_role_block = f"\n## 役割定義\n{checker_extra}\n" if checker_extra else ""

checker_prompt = f"""あなたは独立ファクトチェッカー兼監査官（Stage 1.5）です。
以下の Stage 1 調査ブリーフ（`raw_race_brief`）に含まれる全事実を批判的にダブルチェックし、誤記の訂正・根拠不十分データの `未確認` 降格・機械検証を行って、確定ファクト台帳（`verified_race_brief`）および監査ログ（`fact_audit_report`）を作成してください。

## 対象条件
- 対象レース・質問: {race_query}
- 補足条件: {extra_notes or "なし"}

## 必須検証プロセス
1. 開催競馬場の気象庁公式予報を `run_command` で直接取得し照合すること：
   `python -X utf8 "{fetch_script}" --jma-venue <競馬場名> --format markdown`
2. 重要なJRA公式／netkeiba URLを `fetch_verified_source.py --url "<URL>" --format markdown` や独立 `search_web` で照合し、対象年・開催日・全出走馬の枠/馬番/騎手/斤量・父/母父・競馬場別/距離別着度数に前年混同や取り違えがないか確認すること。
3. 「〜程度」「〜付近」などの曖昧な記述や一次裏付けのない数値は容赦なく `未確認` に降格すること。
4. 検証後の主要ファクト台帳JSONを作成し、必ず `run_command` で機械検証＆サニタイズを実行すること：
   `python -X utf8 "{validator_script}" --stdin --sanitize --format markdown`
5. 出力は必ず「### 第1部：確定ファクト台帳（verified_race_brief）」と「### 第2部：ファクトチェック監査ログ（fact_audit_report）」の2部構成にすること。
{checker_role_block}
## Stage 1 調査ブリーフ (raw_race_brief)
{raw_race_brief}
"""

verified_package = await agent(
    prompt=checker_prompt,
    schema={"type": "string"},
    role="独立ファクトチェック・ダブルチェック監査",
    type_name=_agent_type("keiba-fact-checker"),
    model=worker_model,
)
log("Stage 1.5 完了: 確定ファクト台帳と監査ログを生成しました。")

phase("Stage 2: 4専門サブエージェント並列分析（確定台帳ロック）")

specialists = [
    (
        "keiba-pace-analyst",
        "keiba-pace-analyst.md",
        "展開・ペース分析",
        "初角通過率・逃げ回数・マクリ傾向・PCI・4角比率・距離増減・脚質分布から隊列、ラップ質、展開利・不利（砂被り等）を分析してください。",
    ),
    (
        "keiba-weather-track-pedigree",
        "keiba-weather-track-pedigree.md",
        "天候・馬場・血統・コース適性分析",
        "天候予報・降水・風・芝/ダート別道悪構造・トラックバイアス、急坂/平坦・開催場別・距離別・コース別実績と血統（父・母父）・馬場変化シナリオを分析してください。",
    ),
    (
        "keiba-form-jockey-training",
        "keiba-form-jockey-training.md",
        "能力・調教・騎手分析",
        "近3走のレースレベル/クラス比較、条件替わり（場/距離/芝ダ）、隠れ好走、ローテ（鉄砲実績）・輸送・馬体重レンジ・馬具変更・追い切り、騎手コンビ成績/乗り替わりを分析してください。",
    ),
    (
        "keiba-odds-value-critic",
        "keiba-odds-value-critic.md",
        "オッズ期待値・反証批評",
        "想定オッズと実力の乖離、過剰人気バイアス（前走着順・有名騎手乗替等）、妙味ある穴馬、上位人気馬の死角・敗戦シナリオ、控除率を踏まえた券種戦略を分析してください。",
    ),
]


def _build_specialist_prompt(agent_file: str, title: str, job_desc: str) -> str:
    extra = _agent_instructions(agent_file)
    role_block = f"\n## 役割定義\n{extra}\n" if extra else ""
    return f"""あなたは「{title}」の専門アナリストです。以下の Stage 1.5 確定ファクト台帳（`verified_race_brief`）**のみ**を事実ソースとして専門分析を行ってください。

## 対象条件
- 対象レース・質問: {race_query}
- 予算目安: {budget}円
- 希望券種・スタンス: {bet_preferences}
- 補足条件: {extra_notes or "なし"}

## 厳守事項（確定ファクト台帳ロック）
- ミッション：{job_desc}
- 台帳に記載されていない着度数・血統・時計・馬体重・オッズ・過去走を記憶や推測で補完しないこと。
- 台帳で「未確認」とされた項目は、分析でもそのまま「未確認」として扱うこと。
- **高密度出力**：確定台帳の全頭一覧表を丸写しせず、要点を簡潔に整理した上で末尾に必ず担当観点の「定量スコア表（主要評価馬 0〜100点＋1行根拠）」をMarkdown表で出力すること。
{role_block}
## Stage 1.5 確定ファクト台帳 ＆ 監査ログ
{verified_package}
"""


analyst_reports = await parallel(
    specialists,
    lambda spec: agent(
        prompt=_build_specialist_prompt(spec[1], spec[2], spec[3]),
        schema={"type": "string"},
        role=spec[2],
        type_name=_agent_type(spec[0]),
        model=worker_model,
    ),
)
log("Stage 2 完了: 4専門アナリストの分析が出揃いました。")

pace_report, weather_pedigree_report, form_report, odds_critic_report = analyst_reports

phase("Stage 3: 統合予想・反証批評・買い目＆資金管理")
strategist_extra = _agent_instructions("keiba-betting-strategist.md")
strategist_role_block = f"\n## 役割定義\n{strategist_extra}\n" if strategist_extra else ""

strategist_prompt = f"""あなたはチーフ予想家兼ベッティング・ストラテジストです。
以下の Stage 1.5 確定ファクト台帳・監査ログ、および Stage 2 の4専門アナリストのレポートを統合し、プロが見ても納得できる最終予想レポートと推奨買い目を作成してください。

## ユーザー指定条件
- 対象レース・質問: {race_query}
- 予算上限: {budget}円
- 希望券種・スタンス: {bet_preferences}
- 補足条件: {extra_notes or "なし"}

## 必須実行手順
1. read_file でテンプレート `{report_template}` を確認し、その8セクション構成（第3章の定量スコア統合表、第7章のファクトチェック監査サマリーを含む）に従って出力を作成すること。
2. **事実整合性ゲート**：Stage 2 の各分析で引用された数値や実績が `verified_race_brief` に存在するか最終照合し、台帳に根拠がない記述や曖昧表現（「〜程度」等）は必ず除外するか「未確認／要当日確認」に直すこと。
3. **3連単1〜2候補の必須化＆実オッズ照会**：買い目には**必ず `3連単` を1〜2点含めること（`3連複` と同じ3頭構成の重複を許容）**。`race_id` が判明しており発売中／確定済みなら `python -X utf8 "{bundle_script}" --race-id <race_id> --lookup-odds "券種:買い目"` で実オッズを確認すること。
4. 出走馬・買い目が組める場合は、4専門家の定量スコアから推定確率 `est_prob` を設定し、必ず run_command で以下を実行して投資配分（`kelly`/`dutch`/`manual`・100円単位）・EV・予算内収支・合成オッズ・トリガミ・3連単点数・3連複重複を検証すること：
   `python -X utf8 "{calc_script}" --stdin --format markdown --strict --require-trifecta`
5. 確定実レース（12桁 `race_id` あり）で買い目を組んだ場合は、必ず `python -X utf8 "{eval_script}" record --stdin` で予想履歴（`history/predictions.jsonl`）を自動保存すること。
6. 架空レースや出馬表未確定で買い目が組めない場合は、捏造せず誠実に未確認事項を報告し、免責事項を付すこと。
7. 的中保証表現は禁止し、末尾に免責事項を必ず含めること。
{strategist_role_block}
---
### [Stage 1.5] 確定ファクト台帳 ＆ ファクトチェック監査ログ
{verified_package}

---
### [Stage 2-1] 展開・ペース分析
{pace_report}

---
### [Stage 2-2] 天候・馬場・血統・コース適性分析
{weather_pedigree_report}

---
### [Stage 2-3] 能力・実績・調教・騎手分析
{form_report}

---
### [Stage 2-4] オッズ期待値・穴馬・反証批評
{odds_critic_report}
"""

final_report = await agent(
    prompt=strategist_prompt,
    schema={"type": "string"},
    role="統合予想・買い目資金管理",
    type_name=_agent_type("keiba-betting-strategist"),
)
log("Stage 3 完了: 最終予想レポートを生成しました。")
print(final_report)
