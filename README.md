# 競馬予想マルチエージェント (`keiba_agent`)

**Google Antigravity 上でそのまま動く、完全無料（外部APIキー・追加パッケージ不要）の競馬予想システム**です。  
複数の専門サブエージェントと Python 標準ライブラリの決定論的スクリプトが連携し、一次ソース検証済みの予想根拠と推奨買い目（3連単含む）を出力します。

---

## 収録プラグイン（役割を完全分離）

| プラグイン | バージョン | 役割 | 起動例 |
|---|---:|---|---|
| **keiba-predictor** | v2.2.0 | **ガチ予想＋WIN5フル精度**（4段階パイプライン・EV/Kelly・3連単必須・WIN5全5R×4専門20並列） | 「有馬記念を予算5,000円で予想して」 / 「今週のWIN5を予算1万円で予想して」 |
| **hanuke-ojisan-predictor** | v1.0.0 | **お笑い専用「歯抜けおじさん予測」**＋A4新聞風PDF自動生成 | 「歯抜けおじさん予測で有馬記念を予想して」 |

---

## 主な特徴

- **一次データ一括取得＆リアルタイムオッズAPI**（`fetch_race_bundle.py`）  
  netkeiba の出馬表・全馬過去成績（場別/距離別/回り/道悪/PCI/隠れ好走）・当日先行レースのトラックバイアス・気象庁JSON・公式JRAオッズ（単勝〜3連単）を並列一括取得します。
- **4層ファクトチェック＆台帳ロック（ハルシネーション抑止）**  
  Stage 1 収集後、Stage 1.5（`keiba-fact-checker` + `fact_ledger_validator.py`）が根拠URLや曖昧表現（「〜程度」等）を機械検査・サニタイズし、Stage 2 の4専門家は確定台帳のみ（`read_file` 限定）を参照します。
- **定量スコア × 期待値(EV)/Kelly × 3連単必須化**（`bet_calculator.py`）  
  4専門家の0〜100点定量スコアから推定勝率と EV を算出し、**3連単1〜2候補（3連複との重複許容）**を含めて `manual` / `equal` / `dutch` / `kelly` で100円単位・トリガミ検証を行います。
- **予想履歴＆回収率自動集計**（`evaluate_results.py`）  
  `history/predictions.jsonl` / `history/win5_predictions.jsonl` への予想記録と、レース確定後の公式払戻照合（単一レース＆WIN5の通算ROI・脚別突破率・Brier Score）を自動化します。
- **WIN5 高精度フル並列最適化**（`fetch_win5_bundle.py` / `win5_optimizer.py`）  
  対象5レース＋キャリーオーバー＋混戦度を8並列Pythonで数秒取得＆レース別台帳へ分離し、Stage 2 では**全5R×4専門（計20体）を高速同時並列**（単一レースと同等精度）で実行して予算内最適フォーメーション（`balanced` / `max_hit` / `max_ev` / 複数重複除外）を構築します。

---

## クイックスタート

**必要なもの**: [Google Antigravity](https://antigravity.google) / Git / Python 3.8 以上（標準ライブラリのみ）

```powershell
# 1. リポジトリを取得（更新時は git pull origin main）
git clone https://github.com/shanatan74-cloud/keiba_agent.git
cd keiba_agent
```

2. Antigravity の **Projects** から `keiba_agent` フォルダを開く（`.agents/plugins/` が自動認識されます）。
3. チャット欄に予想したいレース条件を送信する（検索・Python実行の確認が出たら許可）。

---

## 使い方（チャット入力例）

- **通常予想**: 「今週末の重賞を予算10,000円で予想して。天候・馬場状態も含めて買い目を出して」
- **WIN5予想**: 「今週のWIN5を予算10,000円で高精度予想して。1点突破レースと広めレースの配分も出して」
- **お笑い予想**: 「歯抜けおじさん予測でチャンピオンズカップを予想して」

---

## 処理フロー（`keiba-predictor`）

```mermaid
flowchart TD
    U["ユーザー依頼"] --> O["オーケストレーター"]
    O --> S1["Stage 1: keiba-researcher<br/>fetch_race_bundle.py + Web検索"]
    S1 --> FC["Stage 1.5: keiba-fact-checker<br/>ダブルチェック + fact_ledger_validator.py"]
    FC --> S2["Stage 2: 4専門パネル並列（台帳ロック / 0-100点採点）<br/>展開 / 天候・馬場・血統 / 能力・調教・騎手 / 期待値・反証"]
    S2 --> S3["Stage 3: keiba-betting-strategist<br/>定量統合・実オッズ照会・3連単1-2点必須"]
    S3 --> CALC["bet_calculator.py<br/>EV / Kelly・Dutch配分 / 合成オッズ検証"]
    CALC --> OUT["最終レポート + evaluate_results.py（履歴保存＆事後ROI集計）"]
```

---

<details>
<summary>ディレクトリ構成 ＆ テストコマンド（クリックで展開）</summary>

```text
.agents/plugins/keiba-predictor/          # ガチ予想＋WIN5プラグイン (v2.1.0)
├── plugin.json / rules/AGENTS.md
├── agents/ (8サブエージェント: 単一レース7体 + keiba-win5-strategist)
└── skills/keiba-prediction/
    ├── SKILL.md / workflows/ (predict_race.py, predict_win5.py)
    ├── references/ (report_template.md, win5_report_template.md)
    └── scripts/
        ├── fetch_verified_source.py      # 気象庁JSON・一次ページ取得
        ├── fetch_race_bundle.py          # 単一R一括データ集計・公式オッズAPI
        ├── fetch_win5_bundle.py          # WIN5 5レース一括取得・1着指標・混戦度
        ├── fact_ledger_validator.py      # 台帳機械検証・サニタイズ
        ├── bet_calculator.py             # EV / Kelly・Dutch配分・トリガミ判定
        ├── win5_optimizer.py             # WIN5組合せ最適化・重複排除・EV試算
        └── evaluate_results.py           # 単一R＆WIN5履歴記録・結果照合・ROI集計

.agents/plugins/hanuke-ojisan-predictor/  # お笑い専用プラグイン (v1.0.0・完全分離)
├── plugin.json / rules/AGENTS.md
├── agents/ (ojisan-race-scout / hanuke-ojisan-tipster)
└── skills/hanuke-ojisan-prediction/scripts/render_ojisan_infographic.py

tests/                                    # ユニットテスト (26件)
```

```powershell
python -X utf8 -m unittest discover -s tests -v
```

</details>

---

## 注意事項
- 馬券の購入代行・投票サイト（即PAT等）へのログイン操作は一切行いません。
- 出力内容は公開情報に基づく分析であり、的中や利益を保証するものではありません。馬券購入はご自身の判断と責任で行ってください。
