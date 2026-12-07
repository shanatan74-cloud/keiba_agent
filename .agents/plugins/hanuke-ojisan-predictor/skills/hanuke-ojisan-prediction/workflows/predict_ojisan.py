"""Dynamic Antigravity workflow for the Hanuke Ojisan comedy prediction + infographic PDF."""

from datetime import datetime
from pathlib import Path
import re

race_query = args.get("race_query", "").strip()
if not race_query:
    raise ValueError("args['race_query'] is required.")

budget = args.get("budget", 3000)
extra_notes = args.get("extra_notes", "")
scout_model = str(args.get("scout_model", "flash")).strip() or "flash"
use_self_fallback = bool(args.get("use_self_fallback", False))

ws_root = Path(WORKSPACES[0]) if WORKSPACES else Path.cwd()
plugin_root = ws_root / ".agents" / "plugins" / "hanuke-ojisan-predictor"
agents_dir = plugin_root / "agents"
render_script = (
    plugin_root
    / "skills"
    / "hanuke-ojisan-prediction"
    / "scripts"
    / "render_ojisan_infographic.py"
)

output_pdf_raw = args.get("output_pdf", "").strip()
if output_pdf_raw:
    output_pdf = Path(output_pdf_raw)
else:
    slug = re.sub(r"[^0-9A-Za-zぁ-んァ-ヶ一-龠]+", "_", race_query).strip("_")[:28] or "race"
    date_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_pdf = ws_root / "reports" / f"ojisan_{date_tag}_{slug}.pdf"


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


phase("Stage 1: 実在レース＆出走馬スカウト")
log(f"歯抜けおじさん予測起動 / 対象: {race_query} / 軍資金: {budget}円")

scout_extra = _agent_instructions("ojisan-race-scout.md")
scout_role_block = f"\n## 役割定義\n{scout_extra}\n" if scout_extra else ""

scout_prompt = f"""「歯抜けおじさん予測」のために、実在する対象レースの基本条件・天候・出走馬一覧（枠番・馬番・馬名・騎手・想定人気/オッズ）を Web検索で収集してください。

## 対象条件
- レース指定: {race_query}
- 補足: {extra_notes or "なし"}

## 注意
- 必ず実在の出走馬・馬番を収集し、存在しないレースや出馬表未確定の場合は冒頭にその旨を明記してください。
- 確認できない数値は「未確認」と記載し、参照URL一覧を添えてください。
{scout_role_block}"""

scout_brief = await agent(
    prompt=scout_prompt,
    schema={"type": "string"},
    role="実在レース＆出走馬スカウト",
    type_name=_agent_type("ojisan-race-scout"),
    model=scout_model,
)
log("Stage 1 完了: 実在出馬表ブリーフを取得しました。")

phase("Stage 2: 歯抜けおじさん予測＆インフォグラフィックPDF自動生成")
tipster_extra = _agent_instructions("hanuke-ojisan-tipster.md")
tipster_role_block = f"\n## 役割定義\n{tipster_extra}\n" if tipster_extra else ""

tipster_prompt = f"""あなたは「歯抜けおじさん予測」の主役です。
以下の実在レース情報をもとに、歯の抜けた愛嬌ある大穴党おじさんになりきって爆笑のお笑い予想を組み立て、出走馬が確定している場合は**必ずインフォグラフィックPDFを自動生成**してください。

## 指定条件
- レース: {race_query}
- 財布の軍資金上限: {budget}円（100円単位・予算内厳守。もつ煮や缶ビール代を残すのも可）
- 補足: {extra_notes or "なし"}
- **出力PDFパス**: `{output_pdf}`

## 必須手順（出走馬が確認できている場合）
1. オカルト＆私情サイン（2〜3個）、赤ペン印（◎○▲☆消）、買い目（合計投資額 <= {budget}円、100円単位）、痛い失敗談、迷言、エンタメ免責事項を JSON にまとめる。
2. `run_command` で以下を実行し、`{{"ok": true, ...}}` と PDF ファイル生成を確認すること：
   `python -X utf8 "{render_script}" --stdin --output-pdf "{output_pdf}"`
3. 生成された PDF パス（`{output_pdf}`）と、歯抜けおじさんの爆笑予想レポート本文を返すこと。
4. もし対象レースが存在しない／出馬表未確定の場合は、架空の馬を作らず自虐ネタで謝罪・撤収すること。
{tipster_role_block}
---
## Stage 1 実在レースブリーフ
{scout_brief}
"""

ojisan_output = await agent(
    prompt=tipster_prompt,
    schema={"type": "string"},
    role="歯抜けおじさん予測＆PDF生成",
    type_name=_agent_type("hanuke-ojisan-tipster"),
)
log("Stage 2 完了: 歯抜けおじさん予測＆インフォグラフィックPDF生成が完了しました。")
print(ojisan_output)
