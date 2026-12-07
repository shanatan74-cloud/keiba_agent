---
name: hanuke-ojisan-prediction
description: >-
  お笑い専用の「歯抜けおじさん予測」スキル。ユーザーが「歯抜けおじさん予測」「歯抜けおじさん」「お笑い予想」「ネタ予想」を明示的に依頼したときのみ起動し、実在の出走馬に対するオカルト大穴予想とA4インフォグラフィックPDFを自動生成する（通常のガチ予想とは完全分離）。
---

# 歯抜けおじさん予測・実行手順（お笑い・エンタメ専用）

> **分離原則**: 通常の競馬予想には絶対に使用せず、ユーザーが明示的に「歯抜けおじさん予測」「お笑い予想」を指定したときのみ使うこと。

## Step 1: 入力条件の整理とPDF出力パスの決定

1. **禁止事項チェック**: 購入代行（即PAT等）の依頼は拒否する。
2. **パラメータ整理**:
   - `race_query`: 対象レース名・開催日・競馬場
   - `budget`: おじさんの財布の軍資金（円）。未指定時はデフォルト **`3000`** 円とする。
   - `extra_notes`: ユーザーの追加ネタ希望や条件
   - `output_pdf`: `<workspace_root>/reports/ojisan_<YYYYMMDD>_<レース略称>.pdf`

## Step 2: 2段階パイプライン実行（推奨：`run_workflow`）

`run_workflow` で以下を実行する：

- `ScriptPath`: `<workspace_root>/.agents/plugins/hanuke-ojisan-predictor/skills/hanuke-ojisan-prediction/workflows/predict_ojisan.py`
- `Description`: `"歯抜けおじさん予測（お笑い＋PDF生成）: <レース名>"`
- `Args`:
  ```json
  {
    "race_query": "...",
    "budget": 3000,
    "extra_notes": "..."
  }
  ```

## Step 3: フォールバック（`invoke_subagent` 直接呼び出し）

1. `TypeName="ojisan-race-scout"`（Role: `"実在レース＆出走馬スカウト"`）で実在出馬表を取得。
2. `TypeName="hanuke-ojisan-tipster"`（Role: `"歯抜けおじさん予測＆PDF生成"`）を起動し、爆笑予想＋`scripts/render_ojisan_infographic.py` による PDF 生成を実行。

## Step 4: 最終検品チェックリスト

- 実在の馬番・馬名が使われているか（対象外レース時は架空馬を捏造せず自虐撤収しているか）。
- 合計投資額が `budget` 以内（100円単位）か。
- **インフォグラフィック PDF が実際に出力されているか**（出力パスを `file://` リンクでユーザーへ提示すること）。
- 現実の的中保証表現がなく、お笑い・エンタメ専用の免責事項が付与されているか。
