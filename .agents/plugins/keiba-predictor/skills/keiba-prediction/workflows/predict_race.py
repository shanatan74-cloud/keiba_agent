"""Dynamic Antigravity workflow for multi-agent horse race prediction."""

from pathlib import Path

race_query = args.get("race_query", "").strip()
if not race_query:
    raise ValueError("args['race_query'] is required.")

budget = args.get("budget", 10000)
bet_preferences = args.get("bet_preferences", "おまかせ（期待値重視）")
extra_notes = args.get("extra_notes", "")
use_self_fallback = bool(args.get("use_self_fallback", False))

ws_root = Path(WORKSPACES[0]) if WORKSPACES else Path.cwd()
plugin_root = ws_root / ".agents" / "plugins" / "keiba-predictor"
agents_dir = plugin_root / "agents"
calc_script = (
    plugin_root / "skills" / "keiba-prediction" / "scripts" / "bet_calculator.py"
)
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
log(f"対象: {race_query} / 予算: {budget}円 / 希望券種: {bet_preferences}")

research_extra = _agent_instructions("keiba-researcher.md")
research_role_block = f"\n## 役割定義\n{research_extra}\n" if research_extra else ""
research_prompt = f"""対象レースのリサーチと気象・馬場コンディション収集を実施してください。

## ユーザー指定条件
- 対象レース・質問: {race_query}
- 予算目安: {budget}円
- 希望券種・スタンス: {bet_preferences}
- 補足条件: {extra_notes or "なし"}

## 指示
Web検索（search_web）で出馬表、天候予報（雨・風・降水確率）、発表馬場状態、クッション値・含水率、コース替わり・直近トラックバイアス、近走成績・**馬毎の開催競馬場別・距離別・当該コース×距離の過去実績（初コース/初距離/未確認を区別）**・追い切り・血統（父・母父）・想定オッズを出典URL付きで収集し、事実ベースの調査ブリーフ（race_brief）を返してください。確認できない項目は推測せず必ず「未確認」と明記してください。
{research_role_block}"""

race_brief = await agent(
    prompt=research_prompt,
    schema={"type": "string"},
    role="リサーチ＆気象・馬場収集",
    type_name=_agent_type("keiba-researcher"),
)
log("Stage 1 完了: race_brief を取得しました。")

phase("Stage 2: 4専門サブエージェント並列分析")

specialists = [
    (
        "keiba-pace-analyst",
        "keiba-pace-analyst.md",
        "展開・ペース分析",
        "脚質分布、隊列予測、想定ペース、コース形状、展開利・不利を分析してください。",
    ),
    (
        "keiba-weather-track-pedigree",
        "keiba-weather-track-pedigree.md",
        "天候・馬場・血統・コース適性分析",
        "天候予報・降水・風・トラックバイアス、馬毎の開催競馬場別・距離別・コース別の過去実績と血統（父・母父）・道悪適性、馬場変化シナリオを分析してください。",
    ),
    (
        "keiba-form-jockey-training",
        "keiba-form-jockey-training.md",
        "能力・調教・騎手分析",
        "レースレベル比較、条件替わり（競馬場・距離替わり）によるパフォーマンス変動、上がり3F・走破時計、ローテ・追い切り状態、騎手相性・勝負気配を分析してください。",
    ),
    (
        "keiba-odds-value-critic",
        "keiba-odds-value-critic.md",
        "オッズ期待値・反証批評",
        "想定オッズと実力の乖離、過剰人気の危険馬、妙味ある穴馬、上位人気馬の死角・敗戦シナリオを分析してください。",
    ),
]


def _build_specialist_prompt(agent_file: str, title: str, job_desc: str) -> str:
    extra = _agent_instructions(agent_file)
    role_block = f"\n## 役割定義\n{extra}\n" if extra else ""
    return f"""あなたは「{title}」の専門アナリストです。以下の Stage 1 調査ブリーフをもとに専門分析を行ってください。

## 対象条件
- 対象レース・質問: {race_query}
- 予算目安: {budget}円
- 希望券種・スタンス: {bet_preferences}
- 補足条件: {extra_notes or "なし"}

## ミッション
{job_desc}
必要があれば追加で search_web を実行して事実を補足してください。確認できない項目を創作せず、必ず「未確認」と明記してください。
{role_block}
## Stage 1 調査ブリーフ (race_brief)
{race_brief}
"""


analyst_reports = await parallel(
    specialists,
    lambda spec: agent(
        prompt=_build_specialist_prompt(spec[1], spec[2], spec[3]),
        schema={"type": "string"},
        role=spec[2],
        type_name=_agent_type(spec[0]),
    ),
)
log("Stage 2 完了: 4専門アナリストの分析が出揃いました。")

pace_report, weather_pedigree_report, form_report, odds_critic_report = analyst_reports

phase("Stage 3: 統合予想・反証批評・買い目＆資金管理")
strategist_extra = _agent_instructions("keiba-betting-strategist.md")
strategist_role_block = f"\n## 役割定義\n{strategist_extra}\n" if strategist_extra else ""

strategist_prompt = f"""あなたはチーフ予想家兼ベッティング・ストラテジストです。
以下の Stage 1 調査ブリーフおよび Stage 2 の4専門アナリストのレポートを統合し、プロが見ても納得できる最終予想レポートと推奨買い目を作成してください。

## ユーザー指定条件
- 対象レース・質問: {race_query}
- 予算上限: {budget}円
- 希望券種・スタンス: {bet_preferences}
- 補足条件: {extra_notes or "なし"}

## 必須実行手順
1. read_file でテンプレート `{report_template}` を確認し、その8セクション構成に従って出力を作成すること。
2. 出走馬・買い目が組める場合は、必ず run_command で以下を実行し、投資配分（100円単位）・予算内収支・合成オッズ・トリガミ判定を決定論的に検証すること:
   `python -X utf8 "{calc_script}" --stdin --format markdown --strict`
   （または JSON ファイルを渡さず PowerShell からパイプ等で `--stdin` 実行する。予算超過や意図しないトリガミが出た場合は買い目・配分を見直して再実行すること）
3. 架空レースや出馬表未確定で買い目が組めない場合は、捏造せず誠実に未確認事項を報告し、免責事項を付すこと。
4. 的中保証表現は禁止し、末尾に免責事項を必ず含めること。
{strategist_role_block}
---
### [Stage 1] 調査ブリーフ (race_brief)
{race_brief}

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
