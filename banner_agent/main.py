"""
バナー作成AIエージェント エントリーポイント
- .env からAPIキー等の秘匿情報を読み込む
- settings.yaml からモデル名・バナー仕様等の非秘匿設定を読み込む
- 両者を統合してワークフローエンジンとWebhookサーバーを起動する
"""

import logging
import os
import sys

import yaml
from dotenv import load_dotenv

# プロジェクトルートをsys.pathに追加
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from chatwork.client import ChatworkClient
from server.webhook_server import create_app
from workflow.workflow_engine import WorkflowEngine


def load_env(env_path: str) -> None:
    """
    .envファイルを読み込み、環境変数として設定する。
    .envが存在しない場合はエラーメッセージを表示して終了する。
    """
    if not os.path.exists(env_path):
        print(f"\nエラー: .env ファイルが見つかりません: {env_path}")
        print("以下のコマンドでテンプレートからコピーしてください:")
        print(f"  cp .env.example .env")
        print("コピー後、.env にAPIキーを記入してください。")
        sys.exit(1)

    load_dotenv(env_path, override=True)


def load_yaml_config(config_path: str) -> dict:
    """settings.yamlを読み込む（秘匿情報を含まない設定のみ）"""
    with open(config_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_config(yaml_config: dict) -> dict:
    """
    settings.yaml の設定と .env の環境変数を統合して
    アプリケーション全体で使うconfig dictを構築する。

    秘匿情報は全て os.environ から取得する。
    """
    config = dict(yaml_config)

    # --- .env から秘匿情報を注入 ---
    config["chatwork"] = {
        "api_token": os.environ.get("CHATWORK_API_TOKEN", ""),
        "room_id": os.environ.get("CHATWORK_ROOM_ID", ""),
        "webhook_token": os.environ.get("CHATWORK_WEBHOOK_TOKEN", ""),
    }

    config.setdefault("claude", {})
    config["claude"]["api_key"] = os.environ.get("CLAUDE_API_KEY", "")

    config.setdefault("gemini", {})
    config["gemini"]["api_key"] = os.environ.get("GEMINI_API_KEY", "")

    return config


def validate_config(config: dict) -> list[str]:
    """秘匿情報が正しく設定されているか検証する"""
    errors = []

    required_env_vars = {
        "CHATWORK_API_TOKEN": config.get("chatwork", {}).get("api_token", ""),
        "CHATWORK_ROOM_ID": config.get("chatwork", {}).get("room_id", ""),
        "CLAUDE_API_KEY": config.get("claude", {}).get("api_key", ""),
        "GEMINI_API_KEY": config.get("gemini", {}).get("api_key", ""),
    }

    for var_name, value in required_env_vars.items():
        if not value or value.startswith("your_"):
            errors.append(f"{var_name} が .env に未設定です")

    return errors


def setup_logging(config: dict) -> None:
    """ログ設定を初期化する"""
    log_config = config.get("logging", {})
    log_level = getattr(logging, log_config.get("level", "INFO").upper(), logging.INFO)
    log_file = log_config.get("file", "./logs/banner_agent.log")

    # ログディレクトリ作成
    os.makedirs(os.path.dirname(log_file), exist_ok=True)

    # ルートロガー設定
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )


def main():
    """メイン処理"""
    project_root = os.path.dirname(os.path.abspath(__file__))

    # --- .env 読み込み ---
    env_path = os.path.join(project_root, ".env")
    print(f".env 読み込み: {env_path}")
    load_env(env_path)

    # --- settings.yaml 読み込み ---
    config_path = os.path.join(project_root, "config", "settings.yaml")
    print(f"設定ファイル読み込み: {config_path}")
    yaml_config = load_yaml_config(config_path)

    # --- 統合config構築 ---
    config = build_config(yaml_config)

    # --- ログ設定 ---
    setup_logging(config)
    logger = logging.getLogger(__name__)

    # --- 設定検証 ---
    errors = validate_config(config)
    if errors:
        for e in errors:
            logger.error("設定エラー: %s", e)
        print("\n設定エラーがあります。.env を確認してください:")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)

    # --- 出力ディレクトリ作成 ---
    os.makedirs(config["output"]["base_dir"], exist_ok=True)
    os.makedirs(config["output"]["session_dir"], exist_ok=True)

    # --- ボット自身のaccount_id取得（自己メッセージ無視のため）---
    cw_client = ChatworkClient(
        api_token=config["chatwork"]["api_token"],
        room_id=config["chatwork"]["room_id"],
    )
    bot_account_id = cw_client.get_my_account_id()
    if bot_account_id:
        config["chatwork"]["bot_account_id"] = bot_account_id
        logger.info("ボットのaccount_id: %s", bot_account_id)
    else:
        logger.warning("ボットのaccount_idを取得できませんでした")

    # --- ワークフローエンジン初期化 ---
    logger.info("ワークフローエンジンを初期化中...")
    engine = WorkflowEngine(config)

    # --- Flaskアプリ生成・起動 ---
    app = create_app(config, engine)
    host = config["server"]["host"]
    # PORT環境変数があればそちらを優先（autoPort対応）
    port = int(os.environ.get("PORT", config["server"]["port"]))

    logger.info("Webhookサーバーを起動します: http://%s:%d/webhook", host, port)
    print(f"\nバナー作成AIエージェント起動")
    print(f"Webhook URL: http://{host}:{port}/webhook")
    print(f"ヘルスチェック: http://{host}:{port}/health")
    print(f"Ctrl+C で停止\n")

    app.run(host=host, port=port, debug=False)


if __name__ == "__main__":
    main()
