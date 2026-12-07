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

4. **4つの定量強化 ＆ 結果PDCA手順（v2.0.0）**
   - Stage 1 では `fetch_race_bundle.py --race-id <id> --include-odds --include-earlier-races` を優先し、全馬戦績・PCI・隠れ好走・当日トラックバイアス・リアルタイムオッズを機械集計する。
   - Stage 2 の4専門家は `verified_race_brief` のみ（`tools: [read_file]` ロック）を参照し、必ず各観点の `0〜100点定量スコア表` を出力する。
   - Stage 3 は `fetch_race_bundle.py --lookup-odds` で候補組み合わせの実オッズを取得し、**`3連単` を1〜2候補（`3連複` との同一3頭重複許容）必ず含め**、`bet_calculator.py --require-trifecta`（`kelly` / `dutch` / `manual`＋`est_prob` EV算出）で検証した上で、`evaluate_results.py record` により `history/predictions.jsonl` へ自動記録する。
   - レース結果確定後やユーザーから収支まとめ・振り返り依頼があった場合は、`evaluate_results.py settle` / `summary` で自動照合・通算ROI・Brier Score 集計を行う。

## Step 4: 最終出力前のオーケストレーター検品チェックリスト

ユーザーへ回答を返す前に、以下6点を必ず確認する：

1. **5大根拠＋定量スコアの網羅**: ①天候・馬場バイアス・当日先行レース傾向、②展開・ペース（PCI含む）、③馬毎の競馬場/距離実績・血統・能力/調教/騎手・オッズ期待値の分析＋4専門家定量スコア統合表、④印（◎○▲△☆）と死角・反証、⑤参照ソースURL、がすべて揃っているか。
2. **3連単1〜2候補＆買い目の数値整合性**: `3連単` が1〜2点含まれているか（`3連複` 重複許容）、合計投資額が予算以内（100円単位）であり、`bet_calculator.py --require-trifecta` によるEV・合成オッズ・トリガミ判定と矛盾がないか。
3. **ハルシネーション抑止（4層防御確認）**: Stage 1.5（`keiba-fact-checker` + `fetch_verified_source.py` + `fact_ledger_validator.py`）のダブルチェックが実施され、未確認情報や曖昧表現（「〜程度」「〜付近」等）が `未確認／要当日確認` に降格されているか、および第7章にファクトチェック監査サマリーが記載されているか。
4. **天候コンティンジェンシー**: 当日の雨量・馬場悪化時の切り替えプランが明記されているか。
5. **予想履歴保存**: 実在の確定 `race_id` の場合、`history/predictions.jsonl` へ記録されているか。
6. **免責事項**: 断定的な的中保証表現がなく、末尾に免責事項が付与されているか。

---

## WIN5 予想モード（単一レース完全同等 4専門×5R＝20体同時並列＆高速化）

ユーザーが **WIN5** の予想・買い目構築を依頼した場合は、単一レース用手順ではなく以下の WIN5 専用パイプラインを実行する。

1. **推奨：`run_workflow` で `predict_win5.py` を実行**
   - `ScriptPath`: `<workspace_root>/.agents/plugins/keiba-predictor/skills/keiba-prediction/workflows/predict_win5.py`
   - `Args`:
     ```json
     {
       "win5_query": "...",
       "target_date": "2026-12-13",
       "budget": 10000,
       "win5_style": "balanced (的中率と期待値のバランス)",
       "depth": "full",
       "worker_model": "flash",
       "extra_notes": "..."
     }
     ```
   - **高速化アーキテクチャ**：Stage 1a で `fetch_win5_bundle.py --workers 8 --split-dir` をPython直接実行（約5秒で5R分離台帳生成）→ Stage 1b/1.5 を5レース並列処理 → Stage 2 で **4専門×5レース＝20体同時並列（`tools: [read_file]` ロック・担当1R台帳のみ参照）** を `worker_model="flash"` で高速完走し、Stage 3（`keiba-win5-strategist`）はフル推論モデル（`"inherit"`）で精密統括する（直前即断時は `depth="fast"` で5体並列も可）。
2. **フォールバック（直接オーケストレーション）**
   - **Stage 1a**: `run_command` で `fetch_win5_bundle.py --date <YYYYMMDD> --include-earlier-races --workers 8 --split-dir <dir>` を直接実行し、5レース分の分離台帳 `leg_1.md`〜`leg_5.md` を作成。
   - **Stage 1b/1.5**: 5レースを並列で定性補足＋独立ファクトチェック（`fact_ledger_validator.py --sanitize`）。
   - **Stage 2（単一レース完全同等・4専門×5R並列／台帳ロック）**: 5レースそれぞれに対して4専門パネル（`keiba-pace-analyst`, `keiba-weather-track-pedigree`, `keiba-form-jockey-training`, `keiba-odds-value-critic`、各1R台帳のみ参照）を並列起動（急ぎ時は `depth="fast"` 5並列）。
   - **Stage 3**: `keiba-win5-strategist` を起動し、`references/win5_report_template.md` 準拠の7章レポートと、`win5_optimizer.py --stdin --format markdown --strict` による最適化済み買い目、`evaluate_results.py win5-record` による `history/win5_predictions.jsonl` 保存を実行する。
3. **WIN5 結果照合・振り返り**
   - 終了後に結果照合・通算成績を尋ねられた場合は、`evaluate_results.py win5-settle` / `win5-summary` を実行する。
