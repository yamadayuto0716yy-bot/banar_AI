# バナー作成AIエージェント - プロジェクト現状ドキュメント

**最終更新日:** 2026-03-09

---

## 1. プロジェクト概要

Chatwork上で人がバナー作成指示を送ると、AIエージェントが指示・商材データ・参考素材URL・競合他社の既存バナーをもとに完成系のバナー案を3案生成し、人が1案を選択後、Chatwork上で修正指示を受け取り修正を繰り返し、最終的にPNGを出力するワークフローシステム。

---

## 2. 確定要件

| # | 項目 | 内容 |
|---|------|------|
| 1 | 開始条件 | Chatwork上の固定1ルームで人が指示を送信 |
| 2 | 受信方式 | Chatwork Webhook（PING検証対応含む） |
| 3 | 入力情報 | 人の指示テキスト、参考素材URL（Webページ or 画像直リンク）、商材データ（Chatworkメッセージ内テキスト）、競合バナー（URL共有 or Chatworkアップロード） |
| 4 | バナーテキスト | 人が指示で直接指定（AIは文言を生成しない） |
| 5 | コピー改善・コンセプト生成 | 独立モジュールとしては作成しない |
| 6 | 初回生成 | AIが3案生成 → 人が1案選択 |
| 7 | 画像生成API | Google Gemini API（Imagen） |
| 8 | テキスト分析LLM | Claude API（Anthropic） |
| 9 | バナーサイズ | 1080x1080px 固定 |
| 10 | 修正ループ | Chatworkメッセージ起点、人が「完了」送信 or 最大3回到達で終了 |
| 11 | 修正時のコンテキスト | 初回指示・商材データ・参考素材分析・競合分析・3案設計意図・選択案・修正履歴・最新修正指示を毎回フル統合 |
| 12 | URL取得失敗時 | Chatworkにエラー通知し、人に代替を求める |
| 13 | 出力形式 | PNG（今フェーズ）、PSD（将来フェーズ） |
| 14 | 実装言語 | Python |
| 15 | 実行環境 | ローカルPC |
| 16 | 商材データ | 案件ごとに異なる、Chatworkメッセージ内テキストで記載 |

---

## 3. ワークフロー

```
[人] Chatworkで指示送信
  |
[Webhook受信] メッセージ解析・セッション作成
  |
[入力収集] 商材データ抽出 / 参考URL取得 / 競合バナー取得
  |  ※URL取得失敗 → Chatworkにエラー通知、人に代替依頼
[分析] Claude APIで参考素材・競合バナーを分析
  |
[プロンプト生成] Claude APIで3案分の画像生成プロンプト作成
  |
[画像生成] Gemini APIで3案生成（1080x1080）
  |
[提示] 3案をChatworkに投稿
  |
[選択待ち] 人が「1」「2」「3」で選択
  |
[修正ループ] (最大3回)
  |- 人が修正指示を送信
  |- フルコンテキスト再統合（10項目）
  |- 修正版プロンプト生成 → 画像再生成
  |- Chatworkに投稿
  |- 人が「完了」→ 終了 / 3回到達 → 終了通知
  |
[出力] 最終PNG保存・Chatworkに最終版投稿
```

---

## 4. ディレクトリ構成

```
バナー作成AI/
├── .claude/
│   ├── launch.json              # devサーバー起動設定
│   └── settings.json            # Claude Code権限設定（.envの読取拒否）
├── .claudeignore                # Claude Codeの読取除外パターン
├── .gitignore                   # Git除外設定
├── docs/
│   └── PROJECT_STATUS.md        # 本ドキュメント
│
└── banner_agent/                # アプリケーション本体
    ├── .env                     # 【秘匿】APIキー等（.claudeignoreで保護）
    ├── .env.example             # .envのテンプレート（Git管理可）
    ├── .claudeignore            # サブディレクトリ用の読取除外
    ├── main.py                  # エントリーポイント
    ├── requirements.txt         # 依存パッケージ
    │
    ├── config/
    │   └── settings.yaml        # 非秘匿設定（モデル名、バナー仕様等）
    │
    ├── server/
    │   └── webhook_server.py    # Flask Webhook受信サーバー（PING対応）
    │
    ├── chatwork/
    │   └── client.py            # Chatwork API送受信クライアント
    │
    ├── analyzers/
    │   ├── message_parser.py    # メッセージ種別判定
    │   ├── url_fetcher.py       # URL取得（HTML/画像両対応）
    │   └── content_analyzer.py  # Claude APIで参考素材・競合分析
    │
    ├── generators/
    │   ├── prompt_builder.py    # Claude APIでGemini用プロンプト構築
    │   └── image_generator.py   # Gemini APIで画像生成
    │
    ├── workflow/
    │   ├── session_manager.py   # セッションJSON永続化
    │   ├── context_builder.py   # 修正時フルコンテキスト再統合
    │   └── workflow_engine.py   # 全体制御オーケストレーター
    │
    ├── models/
    │   └── data_models.py       # Session, BannerProposal, RevisionEntry
    │
    └── output/
        └── file_manager.py      # PNG保存・ディレクトリ管理
```

---

## 5. 秘匿情報の管理

### 方針
- APIキー等の秘匿情報は **`.env` に記載**（settings.yamlには書かない）
- `.env` はClaude Codeから **読み取り不可** に設定
- `.env` はGitにも **コミットしない**

### 保護の仕組み（2重設定）

| 仕組み | ファイル | 設定内容 |
|--------|---------|---------|
| Claude Code権限拒否 | `.claude/settings.json` | `Read / Edit / Write` の全操作で `.env` を deny |
| Claude Code読取除外 | `.claudeignore` | `**/.env` パターン |
| Git除外 | `.gitignore` | `.env` |

### .claude/settings.json の内容

```json
{
  "permissions": {
    "deny": [
      "Read(**/.env)", "Read(.env)", "Read(banner_agent/.env)",
      "Edit(**/.env)", "Edit(.env)", "Edit(banner_agent/.env)",
      "Write(**/.env)", "Write(.env)", "Write(banner_agent/.env)"
    ]
  }
}
```

### 注意事項
- `permissions.deny` 設定は **Claude Codeの新しいセッションから有効** になる
- 設定変更後は一度Claude Codeを再起動してから確認すること

### .env に記載する秘匿情報

| 環境変数 | 取得場所 |
|---------|---------|
| `CHATWORK_API_TOKEN` | Chatwork > サービス連携 > APIトークン |
| `CHATWORK_ROOM_ID` | ルームURLの `#!rid` の後の数字 |
| `CHATWORK_WEBHOOK_TOKEN` | Chatwork Webhook設定画面 |
| `CLAUDE_API_KEY` | https://console.anthropic.com/ |
| `GEMINI_API_KEY` | https://aistudio.google.com/apikey |

---

## 6. 設定ファイルの分離

| 分類 | ファイル | 内容 | Claude Codeから |
|------|---------|------|----------------|
| 秘匿 | `.env` | APIキー5件 | **読めない** |
| 非秘匿 | `config/settings.yaml` | モデル名、バナーサイズ、修正上限等 | 読める |

### settings.yaml で管理する設定

- Claude API モデル名・max_tokens
- Gemini API モデル名
- バナーサイズ（1080x1080）
- 初回生成案数（3）
- 修正上限回数（3）
- 完了キーワード（「完了」「OK」「終了」）
- サーバーホスト・ポート
- 出力ディレクトリパス
- ログレベル・ファイルパス

---

## 7. 各モジュールの役割

| モジュール | 役割 |
|-----------|------|
| `main.py` | .env読み込み → settings.yaml読み込み → 統合config構築 → サーバー起動 |
| `webhook_server.py` | Flaskサーバー。Webhook受信、PING応答、メッセージをworkflow_engineに非同期委譲 |
| `chatwork/client.py` | Chatwork APIラッパー。メッセージ送信（リトライ付き）、ファイルアップロード/ダウンロード |
| `message_parser.py` | メッセージ種別判定（初回指示 / 案選択 / 修正指示 / 完了 / 追加情報 / 不明） |
| `url_fetcher.py` | URLからWebページHTML or 画像バイナリを取得。Content-Type/拡張子で自動判定 |
| `content_analyzer.py` | Claude APIで参考素材（テキスト/画像）・競合バナー（画像ビジョン）を分析 |
| `prompt_builder.py` | Claude APIでGemini用の画像生成プロンプトを構築。初回3案分 / 修正時1案 |
| `image_generator.py` | Gemini APIで1080x1080画像を生成。サイズ不一致時はPillowでリサイズ |
| `session_manager.py` | 案件ごとのセッションをJSONファイルで永続化。サーバー再起動後も復元可能 |
| `context_builder.py` | 修正時に全10項目を統合したフルコンテキストテキストを構築 |
| `workflow_engine.py` | 全体制御オーケストレーター。状態に応じた処理分岐、エラーハンドリング |
| `data_models.py` | Session, BannerProposal, RevisionEntry のデータクラス定義 |
| `file_manager.py` | 出力ディレクトリ管理、最終PNG保存 |

---

## 8. 状態遷移

```
INIT → COLLECTING_INPUT → ANALYZING → GENERATING_PROPOSALS
→ AWAITING_SELECTION → AWAITING_REVISION
→ REVISING → AWAITING_REVISION（ループ最大3回）→ COMPLETED
```

各セッションは `sessions/{session_id}.json` に永続化される。

---

## 9. 修正時のフルコンテキスト再統合（10項目）

修正を重ねても過去の情報を読み落とさないため、`context_builder.py` が毎回以下を統合する:

1. 初回依頼内容
2. 商材データ
3. バナー上のテキスト（変更不可）
4. 参考素材URLの解析結果
5. 競合他社バナーの分析結果
6. 初回に生成した3案の設計意図
7. 人が選んだ案
8. これまでの修正履歴（全件）
9. 最新の修正指示
10. 修正の方針（維持すべき要素と変更してよい要素）

---

## 10. 停止条件

| 条件 | 動作 |
|------|------|
| 人が「完了」「OK」「終了」を送信 | セッション完了 → 最終PNG保存・通知 |
| 修正回数が3回に到達 | Chatworkに上限到達を通知 → 最終PNG保存 |
| 早い方で終了 | どちらか先に到達した条件で終了 |

---

## 11. エラーハンドリング

| エラー | 対応 |
|--------|------|
| URL取得失敗 | Chatworkに通知。人が代替URLを送信すると処理再開 |
| Gemini API失敗 | 自動リトライ1回。それでも失敗ならChatworkに通知 |
| Claude API失敗 | 同上 |
| Chatwork API送信失敗 | 最大3回リトライ |
| 不正なメッセージ | 「認識できませんでした」と返信 |
| セッション不存在 | 新規セッション作成を案内 |

---

## 12. 依存パッケージ

| パッケージ | バージョン | 用途 |
|-----------|-----------|------|
| flask | 3.1.0 | Webhookサーバー |
| requests | 2.32.3 | Chatwork API・URL取得 |
| anthropic | 0.42.0 | Claude API |
| google-genai | 1.3.0 | Gemini API画像生成 |
| pyyaml | 6.0.2 | settings.yaml読み込み |
| Pillow | 11.1.0 | 画像リサイズ |
| beautifulsoup4 | 4.12.3 | HTML解析 |
| python-dotenv | 1.0.1 | .env読み込み |

---

## 13. 起動手順

```bash
cd ~/Desktop/バナー作成AI/banner_agent

# 1. .envファイルを作成（初回のみ）
cp .env.example .env

# 2. .envにAPIキーを記入（エディタで直接編集）
open .env

# 3. 依存パッケージインストール
pip3 install -r requirements.txt

# 4. 起動
python3 main.py
```

起動後の出力:
```
バナー作成AIエージェント起動
Webhook URL: http://0.0.0.0:5000/webhook
ヘルスチェック: http://0.0.0.0:5000/health
Ctrl+C で停止
```

---

## 14. 将来対応（未実装）

| 項目 | 状態 | 備考 |
|------|------|------|
| PSD出力 | 将来フェーズ | PNG出力を優先。PSD生成方式は未決定 |
| コピー改善モジュール | 作成しない | 人が直接テキストを指定する方針 |
| コンセプト生成モジュール | 作成しない | 同上 |

---

## 15. 既知の注意点

1. **macOS ポート5000**: macOS ControlCenter（AirPlay）がポート5000を使用している場合がある。`PORT` 環境変数または `.claude/launch.json` の `autoPort: true` で回避可能
2. **システムPython**: macOSのシステムPython（`/Library/Developer/CommandLineTools/`）はサンドボックス制限あり。Homebrewやvenvの利用を推奨
3. **`.claudeignore` の反映タイミング**: Claude Codeの新しいセッション開始時に適用される。設定変更後は再起動が必要
