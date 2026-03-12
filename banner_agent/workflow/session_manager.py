"""
セッション管理モジュール
案件ごとのセッションデータをJSONファイルで永続化する。
サーバー再起動後もセッションを復元できる。
"""

import json
import logging
import os
from datetime import datetime
from typing import Optional

from models.data_models import Session, SessionStatus

logger = logging.getLogger(__name__)


class SessionManager:
    """セッションのCRUDと永続化を管理する"""

    def __init__(self, session_dir: str, max_revisions: int):
        """
        Args:
            session_dir: セッションJSONの保存ディレクトリ
            max_revisions: 1案あたりの最大修正回数
        """
        self.session_dir = session_dir
        self.max_revisions = max_revisions
        os.makedirs(session_dir, exist_ok=True)
        # メモリ上のアクティブセッションキャッシュ
        self._active_session: Optional[Session] = None

    def create_session(self) -> Session:
        """新しいセッションを作成し、永続化する"""
        session_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        session = Session(
            session_id=session_id,
            max_revisions=self.max_revisions,
        )
        session.update_status(SessionStatus.INIT)
        self._save(session)
        self._active_session = session
        logger.info("新規セッション作成: %s", session_id)
        return session

    def get_active_session(self) -> Optional[Session]:
        """
        現在アクティブなセッション（COMPLETED以外）を取得する。
        メモリキャッシュを優先し、なければファイルから最新を読み込む。
        """
        if self._active_session and self._active_session.status != SessionStatus.COMPLETED.value:
            return self._active_session

        # ファイルから最新のアクティブセッションを探す
        session = self._find_latest_active_session()
        if session:
            self._active_session = session
        return session

    def save_session(self, session: Session) -> None:
        """セッションを永続化する"""
        session.updated_at = datetime.now().isoformat()
        self._save(session)
        self._active_session = session

    def load_session(self, session_id: str) -> Optional[Session]:
        """指定IDのセッションをファイルから読み込む"""
        file_path = self._session_file_path(session_id)
        if not os.path.exists(file_path):
            logger.warning("セッションファイルが存在しません: %s", file_path)
            return None

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            session = Session.from_dict(data)
            logger.info("セッション読込: %s (status=%s)", session_id, session.status)
            return session
        except (json.JSONDecodeError, KeyError) as e:
            logger.error("セッション読込エラー: %s - %s", file_path, e)
            return None

    def complete_session(self, session: Session) -> None:
        """セッションを完了状態にする"""
        session.update_status(SessionStatus.COMPLETED)
        self.save_session(session)
        self._active_session = None
        logger.info("セッション完了: %s", session.session_id)

    def _save(self, session: Session) -> None:
        """セッションをJSONファイルに保存する"""
        file_path = self._session_file_path(session.session_id)
        try:
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(session.to_dict(), f, ensure_ascii=False, indent=2)
            logger.debug("セッション保存: %s", file_path)
        except OSError as e:
            logger.error("セッション保存エラー: %s - %s", file_path, e)

    def _session_file_path(self, session_id: str) -> str:
        """セッションIDからファイルパスを生成する"""
        return os.path.join(self.session_dir, f"{session_id}.json")

    def _find_latest_active_session(self) -> Optional[Session]:
        """保存済みセッションから最新のアクティブなものを探す"""
        if not os.path.exists(self.session_dir):
            return None

        session_files = sorted(
            [f for f in os.listdir(self.session_dir) if f.endswith(".json")],
            reverse=True,  # 新しいものから
        )

        for filename in session_files:
            session_id = filename.replace(".json", "")
            session = self.load_session(session_id)
            if session and session.status != SessionStatus.COMPLETED.value:
                return session

        return None
