"""
Webhook受信サーバー
Flask製のローカルサーバーでChatwork Webhookを受信する。
PING検証リクエストへの応答も処理する。
"""

import hashlib
import hmac
import json
import logging
import base64
from threading import Thread

from flask import Flask, Request, jsonify, request

logger = logging.getLogger(__name__)


def create_app(config: dict, workflow_engine) -> Flask:
    """
    Flaskアプリケーションを生成する。

    Args:
        config: settings.yamlから読み込んだ設定dict
        workflow_engine: WorkflowEngineインスタンス
    """
    app = Flask(__name__)

    webhook_token = config["chatwork"].get("webhook_token", "")

    @app.route("/webhook", methods=["POST"])
    def webhook():
        """Chatwork Webhookのエンドポイント"""
        # --- PING検証 ---
        # Chatwork Webhook設定時に送信される検証リクエスト
        if _is_ping_request(request):
            logger.info("Webhook PING検証リクエストを受信")
            return jsonify({"status": "ok"}), 200

        # --- 署名検証 ---
        if webhook_token and not _verify_signature(request, webhook_token):
            logger.warning("Webhook署名検証失敗")
            return jsonify({"error": "Invalid signature"}), 401

        # --- メッセージ処理 ---
        try:
            payload = request.get_json(force=True)
            logger.info("Webhook受信: %s", json.dumps(payload, ensure_ascii=False)[:200])

            webhook_event = payload.get("webhook_event", {})

            # --- ボット自身が送信したメッセージを無視（自己ループ防止）---
            incoming_message_id = str(webhook_event.get("message_id", ""))
            incoming_account_id = webhook_event.get("account_id")
            bot_account_id = config.get("chatwork", {}).get("bot_account_id")

            # account_idが一致する場合は必ずスキップ（ファイルアップロード通知も含む）
            if bot_account_id and incoming_account_id == bot_account_id:
                logger.info(
                    "ボット自身のメッセージをスキップ: message_id=%s account_id=%s",
                    incoming_message_id, incoming_account_id,
                )
                return jsonify({"status": "ignored"}), 200

            # message_idベースの旧チェック（後方互換）
            if incoming_message_id in workflow_engine.chatwork.sent_message_ids:
                logger.info("ボット送信メッセージをスキップ(id): message_id=%s", incoming_message_id)
                return jsonify({"status": "ignored"}), 200

            message_body = webhook_event.get("body", "")

            # Chatwork Webhookのファイル情報（添付ファイル）
            # Chatwork Webhook v2ではfile情報は直接含まれないため、
            # メッセージ内の[info][/info]タグや[file]タグからfile_idを抽出する
            file_ids = _extract_file_ids(message_body)

            # [dtext:file_uploaded]はChatworkが付加するファイル通知テキスト。
            # 除去した後にユーザーテキストが残るかどうかで判定する。
            body_without_notification = message_body.replace("[dtext:file_uploaded]", "").strip()
            if not body_without_notification and not file_ids:
                # 純粋なファイルアップロード通知のみ（ユーザーテキストもfile_idもなし）→スキップ
                logger.info("ファイルアップロード通知のみのメッセージをスキップ: message_id=%s", incoming_message_id)
                return jsonify({"status": "ignored"}), 200

            if not message_body:
                logger.warning("メッセージ本文が空です")
                return jsonify({"status": "no message"}), 200

            # 非同期でワークフロー処理を実行
            # Webhookは素早くレスポンスを返す必要があるため
            thread = Thread(
                target=_process_message,
                args=(workflow_engine, message_body, file_ids),
                daemon=True,
            )
            thread.start()

            return jsonify({"status": "accepted"}), 200

        except Exception as e:
            logger.exception("Webhook処理エラー: %s", e)
            return jsonify({"error": str(e)}), 500

    @app.route("/health", methods=["GET"])
    def health():
        """ヘルスチェック用エンドポイント"""
        return jsonify({"status": "ok"}), 200

    return app


def _is_ping_request(req: Request) -> bool:
    """Chatwork WebhookのPING検証リクエストかどうかを判定する"""
    # Chatwork Webhook設定時にPOSTで空のbodyまたはテスト用bodyが送られる
    # ヘッダーにX-ChatWorkWebhookSignatureがなければPINGと判定
    content_length = req.content_length or 0
    if content_length == 0:
        return True

    # webhook_event_typeがmessage_created以外、またはbodyが空の場合もPING扱い
    try:
        data = req.get_json(force=True, silent=True)
        if data is None:
            return True
        event_type = data.get("webhook_event_type", "")
        if not event_type:
            return True
    except Exception:
        return True

    return False


def _verify_signature(req: Request, token: str) -> bool:
    """
    Chatwork Webhookの署名を検証する。
    X-ChatWorkWebhookSignatureヘッダーの値と
    リクエストボディのHMAC-SHA256ダイジェストを比較する。
    """
    signature = req.headers.get("X-ChatWorkWebhookSignature", "")
    if not signature:
        # 署名ヘッダーがない場合は検証スキップ
        logger.debug("署名ヘッダーなし、検証スキップ")
        return True

    body = req.get_data()
    # Chatwork WebhookのトークンはBase64エンコードされている
    try:
        decoded_token = base64.b64decode(token)
    except Exception:
        decoded_token = token.encode("utf-8")

    expected = base64.b64encode(
        hmac.new(decoded_token, body, hashlib.sha256).digest()
    ).decode("utf-8")

    return hmac.compare_digest(signature, expected)


def _extract_file_ids(message_body: str) -> list[str]:
    """
    Chatworkメッセージ本文からファイルIDを抽出する。
    Chatworkの[file]タグ形式: [preview id=12345 ht=250]
    """
    import re
    pattern = r'\[preview\s+id=(\d+)'
    matches = re.findall(pattern, message_body)
    return matches


def _process_message(workflow_engine, message_body: str, file_ids: list[str]) -> None:
    """ワークフローエンジンにメッセージを委譲する（非同期実行用）"""
    try:
        workflow_engine.handle_message(message_body, file_ids)
    except Exception as e:
        logger.exception("ワークフロー処理エラー: %s", e)
