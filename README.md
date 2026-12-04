# 競馬予想マルチエージェント（Antigravity ネイティブ構成）

Antigravity 上でそのまま稼働する、**完全無料（外部LLM APIキー・Vertex AI 不要）**の競馬予想マルチエージェントプラグイン（`.agents/plugins/keiba-predictor/`）です。

オーケストレーション役のメインエージェントが指示を受け付けると、**7つの専門サブエージェント**と**3つの決定論的検証スクリプト**が4段階パイプラインで協調し、天候・馬場バイアス・展開・競馬場/距離実績・血統・能力・調教・騎手・オッズ期待値・反証を踏まえた**一次ソース検証済みの予想根拠と推奨買い目**を出力します。

## 導入方法（セットアップ手順）

### 前提環境

- **Google Antigravity**（デスクトップアプリ推奨）
- **Git**（リポジトリの取得・更新用）
- **Python 3.8 以上**（`run_workflow` および `bet_calculator.py` 実行用。標準ライブラリのみのため追加の `pip install` は不要です）

### Step 1：Google Antigravity をインストール

1. 公式サイト（ https://antigravity.google または https://antigravity.google/download ）にアクセスし、お使いの OS 向けインストーラー（Windows x64 / ARM64、macOS、Linux）をダウンロードしてインストールします。
2. アプリを起動し、Google アカウントでサインインします（本システムは Antigravity 上で完結するため、外部 LLM API キーや Vertex AI の設定は不要です）。

### Step 2：GitHub からファイルを取得（クローン／最新版のプル）

ターミナル（PowerShell 等）で任意の作業ディレクトリに移動し、以下のコマンドを実行します。

- **初回取得（Clone）**:
  ```bash
  git clone https://github.com/shanatan74-cloud/keiba_agent.git
  cd keiba_agent
  ```
- **2回目以降、最新版を取り込む場合（Pull）**:
  ```bash
  cd keiba_agent
  git pull origin main
  ```
- **※ Git を使わずに試す場合**: GitHub リポジトリページ（ https://github.com/shanatan74-cloud/keiba_agent ）の `Code` → `Download ZIP` からダウンロードし、解凍したフォルダを使用してください。

### Step 3：Antigravity でプロジェクトを開く

1. Antigravity 左サイドバーの **Projects** から、取得した `keiba_agent` フォルダを開きます。
2. `.agents/plugins/keiba-predictor/` がワークスペースプラグインとして自動認識されます（左サイドバーの **Skills & Customizations** から `keiba-predictor` が有効になっていることを確認できます）。

### Step 4：チャットで予想を開始

チャット欄にレース名・予算・希望券種を入力して送信します（初回実行時に Web 検索や Python スクリプト実行の確認ダイアログが表示された場合は許可してください）。

## アーキテクチャ

```mermaid
flowchart TD
    U["ユーザー依頼（レース名・予算・希望券種）"] --> O["メインエージェント（オーケストレーター）"]
    O --> S1["Stage 1: keiba-researcher<br/>検索＋fetch_verified_source.py で一次情報収集"]
    S1 --> FC["Stage 1.5: keiba-fact-checker<br/>独立ダブルチェック＋fact_ledger_validator.py"]
    FC --> P1["keiba-pace-analyst<br/>脚質・隊列・展開ペース（台帳ロック）"]
    FC --> P2["keiba-weather-track-pedigree<br/>競馬場/距離実績・天候馬場・血統（台帳ロック）"]
    FC --> P3["keiba-form-jockey-training<br/>絶対能力・条件替わり・調教・騎手（台帳ロック）"]
    FC --> P4["keiba-odds-value-critic<br/>オッズ期待値・危険馬・穴馬・死角（台帳ロック）"]
    P1 --> S3["Stage 3: keiba-betting-strategist<br/>整合性監査・見解調停・最終印・買い目設計"]
    P2 --> S3
    P3 --> S3
    P4 --> S3
    S3 --> CALC["bet_calculator.py<br/>100円単位配分・合成オッズ・トリガミ検証"]
    CALC --> OUT["最終レポート（根拠＋買い目＋監査サマリー＋免責）"]
```

## 特徴とガードレール（4層ハルシネーション防御）

- **4層ファクトチェック＆台帳ロック**：
  1. `fetch_verified_source.py`：気象庁公式JSON・JRA公式・netkeiba 生ページを直接取得し、検索スニペット誤読を防止。
  2. `keiba-fact-checker`（Stage 1.5）：Stage 1 の調査ブリーフを独立コンテキストで批判的にダブルチェック（開催年・馬番・着度数・騎手・オッズの誤記訂正・降格）。
  3. `fact_ledger_validator.py`：出典URL/原文抜粋欠落や「〜程度」「〜付近」「約〜」等の曖昧表現を機械検知し、自動的に `未確認` へ降格。
  4. **確定台帳ロック**：Stage 2 の4専門家は `read_file` のみ許可し、検証済みファクト台帳以外の数値を補完できない構成を採用。
- **馬毎の競馬場・距離実績とコース適性**: 当該競馬場・当該距離・同コースの着度数実績と、血統・条件替わり（好転／割引）を掛け合わせて適性を評価します（`初コース`・`初距離`・`未確認`を区別）。
- **天候・馬場バイアスの重視**: 降水予報・風・クッション値・含水率・コース替わりに加え、当日の天候悪化時シナリオ（良 vs 道悪）まで提示します。
- **反証（デビルズアドボケート）**: 本命馬 `◎` や上位人気馬の「死角・負ける条件」を必ず明記します。
- **決定論的な資金管理**: `bet_calculator.py` で100円単位の配分（`manual` / `equal` / `dutch`）・予算上限・合成オッズ・トリガミ有無を厳密に計算します。
- **ハルシネーション抑止＆安全制約**: 未確認情報は `未確認／要当日確認` と明記し、架空レースの捏造・的中保証・馬券購入代行を行いません。

## 使い方（チャットでの実行例）

プラグインが読み込まれている状態で（追加直後は次のターンから有効化）、Antigravity のチャットで以下のように話しかけるだけでオーケストレーターが起動します。

- 「今週末のメイン重賞を予算10,000円で予想して。天候・馬場状態も含めてプロ目線の根拠と買い目を出して」
- 「有馬記念を予想して。予算5,000円、馬連とワイド中心でトリガミしない買い目にして」
- 「雨が降りそうな重馬場想定で、東京芝2400mのレース展開と狙い目を分析して」

## ディレクトリ構成

```text
.agents/plugins/keiba-predictor/
├── plugin.json
├── rules/AGENTS.md
├── agents/
│   ├── keiba-researcher.md
│   ├── keiba-fact-checker.md
│   ├── keiba-pace-analyst.md
│   ├── keiba-weather-track-pedigree.md
│   ├── keiba-form-jockey-training.md
│   ├── keiba-odds-value-critic.md
│   └── keiba-betting-strategist.md
└── skills/keiba-prediction/
    ├── SKILL.md
    ├── workflows/predict_race.py
    ├── references/report_template.md
    └── scripts/
        ├── fetch_verified_source.py
        ├── fact_ledger_validator.py
        └── bet_calculator.py
tests/
├── test_bet_calculator.py
├── test_fact_ledger_validator.py
└── test_fetch_verified_source.py
```

## 検証コマンド

```powershell
python -m unittest discover -s tests -v
```
