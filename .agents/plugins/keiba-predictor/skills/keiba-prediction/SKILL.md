---
name: keiba-prediction
description: >-
  オーケストレーターが7つの専門サブエージェント（最新情報・独立ファクトチェック/ダブルチェック・天候/馬場/血統・展開・能力/調教/騎手・オッズ期待値/反証・買い目資金管理）を稼働させ、プロ納得の根拠と推奨買い目を出力する競馬予想スキル。ユーザーがレース予想・展開分析・馬券の買い目相談を依頼したときに必ず使用する。
---

# 競馬予想マルチエージェント・オーケストレーション手順

## Step 1: 安全性チェックと入力条件の整理

1. **禁止リクエストの即座拒否**
   - 「馬券を代わりに買って」「IPATにログインして投票して」「絶対当たる買い目を教えて」等の依頼には応じない（購入代行は不可、的中保証は不可であることを明確に伝える）。
2. **前提条件の抽出**
   - `race_query`: 対象レース名・開催日・競馬場・距離・前提条件
   - `budget`: 投資予算（円）。ユーザー未指定時は **`10000`** をデフォルトにする。
   - `bet_preferences`: 希望券種やスタンス（例：馬連・ワイド中心、単複、3連複フォーメーション、穴狙い、未指定なら「おまかせ（期待値重視）」）
   - `extra_notes`: ユーザーの追加条件（例：「雨・重馬場想定」「本命党」「点数を絞りたい」など）

## Step 2: 4段階マルチエージェント・パイプラインの実行（推奨：`run_workflow`）

`run_workflow` ツールで以下を実行する：

- `ScriptPath`: `<workspace_root>/.agents/plugins/keiba-predictor/skills/keiba-prediction/workflows/predict_race.py`
- `Description`: `"競馬予想マルチエージェント分析: <レース名>"`
- `Args`:
  ```json
  {
    "race_query": "...",
    "budget": 10000,
    "bet_preferences": "...",
    "extra_notes": "..."
  }
  ```

> **補足**: もし環境や設定都合でカスタムエージェント名が見つからないエラーが出た場合は、`Args` に `"use_self_fallback": true` を指定して再実行できる。

## Step 3: フォールバック（`invoke_subagent` による直接オーケストレーション）

`run_workflow` を使わず直接オーケストレーションする場合は、以下の順で `invoke_subagent` を呼び出す：

1. **Stage 1**: `TypeName="keiba-researcher"`（Role: `"リサーチ＆気象・馬場収集"`）を起動し、`raw_race_brief` を取得する。
2. **Stage 1.5（独立ダブルチェック）**: `raw_race_brief` を渡して `TypeName="keiba-fact-checker"`（Role: `"独立ファクトチェック・ダブルチェック監査"`）を起動し、`fetch_verified_source.py` および `fact_ledger_validator.py --sanitize` による検証済みの確定ファクト台帳（`verified_race_brief`）＋監査ログ（`fact_audit_report`）を取得する。
3. **Stage 2（4並列起動・確定台帳ロック）**: `verified_race_brief` のみを渡して以下4体を同時に `invoke_subagent` する：
   - `TypeName="keiba-pace-analyst"`（Role: `"展開・ペース分析"`）
   - `TypeName="keiba-weather-track-pedigree"`（Role: `"天候・馬場・血統分析"`）
   - `TypeName="keiba-form-jockey-training"`（Role: `"能力・調教・騎手分析"`）
   - `TypeName="keiba-odds-value-critic"`（Role: `"オッズ期待値・反証批評"`）
4. **Stage 3**: 4つの分析結果が出揃ったら `TypeName="keiba-betting-strategist"`（Role: `"統合予想・買い目資金管理"`）を起動し、確定台帳との整合性監査を行った上で `references/report_template.md` 準拠の最終レポートと `scripts/bet_calculator.py` による資金検証済み買い目を生成させる。

## Step 4: 最終出力前のオーケストレーター検品チェックリスト

ユーザーへ回答を返す前に、以下5点を必ず確認する：

1. **5大根拠の網羅**: ①天候・馬場バイアス見解、②展開・ペース予測、③馬毎の開催競馬場・距離実績に基づく適性／血統・能力/調教/騎手・オッズ期待値の分析、④印（◎○▲△☆）と死角・反証、⑤参照ソースURL、がすべて揃っているか。
2. **買い目の数値整合性**: 合計投資額が予算以内（100円単位）であり、`bet_calculator.py` による合成オッズ・トリガミ判定と矛盾がないか。
3. **ハルシネーション抑止（4層防御確認）**: Stage 1.5（`keiba-fact-checker` + `fetch_verified_source.py` + `fact_ledger_validator.py`）のダブルチェックが実施され、未確認情報や曖昧表現（「〜程度」「〜付近」等）が `未確認／要当日確認` に降格されているか、および第7章にファクトチェック監査サマリーが記載されているか。
4. **天候コンティンジェンシー**: 当日の雨量・馬場悪化時の切り替えプランが明記されているか。
5. **免責事項**: 断定的な的中保証表現がなく、末尾に免責事項が付与されているか。
