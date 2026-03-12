"""
Chatwork APIクライアント
メッセージ送信、ファイルアップロード、ファイルダウンロードを担当する。
"""

import logging
import os
from typing import Optional

import requests

logger = logging.getLogger(__name__)

# Chatwork API v2のベースURL
CHATWORK_API_BASE = "https://api.chatwork.com/v2"


class ChatworkClient:
    """Chatwork APIとの通信を担当するクライアント"""

    def __init__(self, api_token: str, room_id: str):
        self.api_token = api_token
        self.room_id = room_id
        self.headers = {"X-ChatWorkToken": self.api_token}
        # メッセージ送信失敗時のリトライ回数
        self.max_retries = 3
        # ボット自身が送信したメッセージIDを記録（自己ループ防止）
        self.sent_message_ids: set = set()

    def send_message(self, message: str) -> Optional[dict]:
        """
        Chatworkルームにメッセージを送信する。
        失敗時は最大max_retries回リトライする。
        """
        url = f"{CHATWORK_API_BASE}/rooms/{self.room_id}/messages"
        payload = {"body": message, "self_unread": 0}

        for attempt in range(1, self.max_retries + 1):
            try:
                response = requests.post(
                    url, headers=self.headers, data=payload, timeout=30
                )
                response.raise_for_status()
                logger.info("メッセージ送信成功 (attempt %d)", attempt)
                result = response.json()
                # 送信したメッセージIDを記録
                msg_id = str(result.get("message_id", ""))
                if msg_id:
                    self.sent_message_ids.add(msg_id)
                return result
            except requests.RequestException as e:
                logger.warning(
                    "メッセージ送信失敗 (attempt %d/%d): %s",
                    attempt, self.max_retries, e
                )
                if attempt == self.max_retries:
                    logger.error("メッセージ送信が全リトライ失敗: %s", e)
                    return None
        return None

    def upload_file(self, file_path: str, message: str = "") -> Optional[dict]:
        """
        Chatworkルームにファイルをアップロードする。
        """
        url = f"{CHATWORK_API_BASE}/rooms/{self.room_id}/files"

        if not os.path.exists(file_path):
            logger.error("アップロード対象ファイルが存在しません: %s", file_path)
            return None

        filename = os.path.basename(file_path)

        try:
            with open(file_path, "rb") as f:
                files = {"file": (filename, f, "application/octet-stream")}
                data = {"message": message}
                response = requests.post(
                    url, headers=self.headers, files=files, data=data, timeout=60
                )
                response.raise_for_status()
                logger.info("ファイルアップロード成功: %s", filename)
                result = response.json()
                # ファイルアップロード通知のmessage_idも記録（自己ループ防止）
                msg_id = str(result.get("message_id", ""))
                if msg_id:
                    self.sent_message_ids.add(msg_id)
                return result
        except requests.RequestException as e:
            logger.error("ファイルアップロード失敗: %s", e)
            return None

    def download_file(self, file_id: str, save_dir: str) -> Optional[str]:
        """
        Chatworkのファイルをダウンロードし、ローカルに保存する。
        返り値はローカル保存先パス。
        """
        # ファイル情報取得
        info_url = (
            f"{CHATWORK_API_BASE}/rooms/{self.room_id}/files/{file_id}"
            f"?create_download_url=1"
        )

        try:
            info_response = requests.get(
                info_url, headers=self.headers, timeout=30
            )
            info_response.raise_for_status()
            file_info = info_response.json()

            download_url = file_info.get("download_url")
            filename = file_info.get("filename", f"file_{file_id}")

            if not download_url:
                logger.error("ダウンロードURLが取得できません: file_id=%s", file_id)
                return None

            # ファイルダウンロード
            dl_response = requests.get(download_url, timeout=60)
            dl_response.raise_for_status()

            os.makedirs(save_dir, exist_ok=True)
            save_path = os.path.join(save_dir, filename)

            with open(save_path, "wb") as f:
                f.write(dl_response.content)

            logger.info("ファイルダウンロード成功: %s -> %s", filename, save_path)
            return save_path

        except requests.RequestException as e:
            logger.error("ファイルダウンロード失敗: %s", e)
            return None

    def get_my_account_id(self) -> Optional[int]:
        """自分自身のChatworkアカウントIDを取得する"""
        url = f"{CHATWORK_API_BASE}/me"
        try:
            response = requests.get(url, headers=self.headers, timeout=30)
            response.raise_for_status()
            return response.json().get("account_id")
        except requests.RequestException as e:
            logger.error("自分のアカウントID取得失敗: %s", e)
            return None

    def get_messages(self, force: bool = False) -> list[dict]:
        """
        ルームのメッセージを取得する。
        Webhook運用時は基本使わないが、フォールバック用に用意。
        """
        url = f"{CHATWORK_API_BASE}/rooms/{self.room_id}/messages"
        params = {"force": 1 if force else 0}

        try:
            response = requests.get(
                url, headers=self.headers, params=params, timeout=30
            )
            response.raise_for_status()
            return response.json()
        except requests.RequestException as e:
            logger.error("メッセージ取得失敗: %s", e)
            return []
