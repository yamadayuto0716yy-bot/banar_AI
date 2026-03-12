"""
メッセージ解析モジュール
Chatworkから受信したメッセージを解析し、
メッセージ種別（初回指示 / 案選択 / 修正指示 / 完了）を判定する。
また、メッセージからURL、商材データ、バナーテキスト等を抽出する。
"""

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

logger = logging.getLogger(__name__)


class MessageType(str, Enum):
    """メッセージの種別"""
    # 初回のバナー作成指示
    NEW_REQUEST = "NEW_REQUEST"
    # 3案から1案を選択（「1」「2」「3」）
    SELECTION = "SELECTION"
    # 修正指示
    REVISION = "REVISION"
    # 完了（ワークフロー終了）
    COMPLETION = "COMPLETION"
    # 追加情報の提供（URL取得失敗後の代替URL等）
    ADDITIONAL_INFO = "ADDITIONAL_INFO"
    # ヒアリング回答（AWAITING_HEARING状態での4項目回答）
    HEARING_RESPONSE = "HEARING_RESPONSE"
    # バナー生成の開始確認（AWAITING_CONFIRMATION状態での「はい」等）
    GENERATION_CONFIRM = "GENERATION_CONFIRM"
    # 判定不能
    UNKNOWN = "UNKNOWN"


@dataclass
class ParsedMessage:
    """メッセージ解析結果"""
    message_type: MessageType
    # 元のメッセージ全文
    raw_text: str
    # 選択された案番号（SELECTIONの場合のみ）
    selected_number: Optional[int] = None
    # メッセージ内のURL一覧
    urls: list[str] = field(default_factory=list)
    # メッセージ本文（URL除去後）
    body_text: str = ""
    # ファイル情報（Chatwork添付ファイル）
    file_ids: list[str] = field(default_factory=list)
    # ラベル付きURL: {"product_lp": "https://...", "article_lp": "https://..."}
    labeled_urls: dict = field(default_factory=dict)
    # ラベル付きファイルID: {"product_image": "12345", "competitor": "67890"}
    labeled_file_ids: dict = field(default_factory=dict)
    # ヒアリング4項目の検出結果
    detected_hearing_fields: dict = field(default_factory=dict)


class MessageParser:
    """Chatworkメッセージの解析を担当する"""

    def __init__(self, completion_keywords: list[str]):
        """
        Args:
            completion_keywords: 完了と判定するキーワードリスト
                                 （settings.yamlから読み込み）
        """
        self.completion_keywords = [kw.strip() for kw in completion_keywords]
        # URL抽出用正規表現
        self._url_pattern = re.compile(
            r'https?://[^\s\]）》」』\)>]+'
        )
        # 案選択判定用（「1」「2」「3」またはそのバリエーション）
        self._selection_pattern = re.compile(
            r'^[　\s]*([1-3])[　\s]*$|'
            r'^[　\s]*案([1-3])[　\s]*$|'
            r'^[　\s]*([1-3])番[　\s]*$|'
            r'^[　\s]*([１２３])[　\s]*$|'
            r'^[　\s]*「([1-3])」[　\s]*$|'
            r'^[　\s]*「([１２３])」[　\s]*$'
        )
        # 全角数字→半角変換マップ
        self._fullwidth_map = str.maketrans("１２３", "123")
        # バナー生成確認キーワード（AWAITING_CONFIRMATION状態で使用）
        self._confirm_keywords = {
            "はい", "yes", "ok", "ок", "生成", "生成開始", "開始", "スタート",
            "start", "proceed", "go", "よし", "おｋ", "おk", "ｙｅｓ",
        }
        # Chatwork特殊タグ除去用パターン
        # [rp aid=XXX to=YYY-ZZZ] - リプライタグ
        # [To:XXX] - メンションタグ
        # [info][title]...[/title]...[/info] - infoタグ
        # [preview id=XXX ht=YYY] - ファイルプレビュータグ（file_id抽出後に除去）
        self._chatwork_tag_pattern = re.compile(
            r'\[rp\s+aid=\d+\s+to=[^\]]+\]|'  # リプライタグ
            r'\[To:\d+\]|'                      # メンションタグ
            r'\[info\].*?\[/info\]|'            # infoタグ（ファイル情報等）
            r'\[hr\]',                          # 水平線タグ
            re.DOTALL
        )

    def parse(
        self,
        message_text: str,
        has_active_session: bool,
        session_status: str = "",
        file_ids: Optional[list[str]] = None,
    ) -> ParsedMessage:
        """
        メッセージを解析し、種別と抽出情報を返す。

        Args:
            message_text: Chatworkメッセージ本文
            has_active_session: アクティブなセッションが存在するか
            session_status: 現在のセッション状態
            file_ids: メッセージに添付されたファイルIDリスト
        """
        # Chatwork特殊タグを除去してからテキスト処理
        text = self._strip_chatwork_tags(message_text.strip())
        urls = self._extract_urls(text)
        body = self._remove_urls(text)
        fids = file_ids or []

        # ラベル付きURL・ファイルID・ヒアリングフィールドを抽出
        labeled_urls = self._extract_labeled_urls(text)
        labeled_file_ids = self._extract_labeled_file_ids(text, fids)
        detected_hearing = self._extract_hearing_fields(text)

        # 完了判定（完了キーワードと完全一致）
        if self._is_completion(body, session_status):
            return ParsedMessage(
                message_type=MessageType.COMPLETION,
                raw_text=text,
                body_text=body,
                urls=urls,
                file_ids=fids,
                labeled_urls=labeled_urls,
                labeled_file_ids=labeled_file_ids,
                detected_hearing_fields=detected_hearing,
            )

        # 案選択判定（AWAITING_SELECTION状態で「1」「2」「3」等）
        selected = self._extract_selection(body)
        if selected is not None and session_status == "AWAITING_SELECTION":
            return ParsedMessage(
                message_type=MessageType.SELECTION,
                raw_text=text,
                selected_number=selected,
                body_text=body,
                urls=urls,
                file_ids=fids,
                labeled_urls=labeled_urls,
                labeled_file_ids=labeled_file_ids,
                detected_hearing_fields=detected_hearing,
            )

        # AWAITING_CONFIRMATION状態 → 「はい」等で生成開始確認
        if session_status == "AWAITING_CONFIRMATION" and has_active_session:
            if body.strip().lower() in self._confirm_keywords:
                return ParsedMessage(
                    message_type=MessageType.GENERATION_CONFIRM,
                    raw_text=text,
                    body_text=body,
                    urls=urls,
                    file_ids=fids,
                    labeled_urls=labeled_urls,
                    labeled_file_ids=labeled_file_ids,
                    detected_hearing_fields=detected_hearing,
                )

        # AWAITING_HEARING状態 → ヒアリング回答（NEW_REQUESTより前に判定）
        if session_status == "AWAITING_HEARING" and has_active_session:
            return ParsedMessage(
                message_type=MessageType.HEARING_RESPONSE,
                raw_text=text,
                body_text=body,
                urls=urls,
                file_ids=fids,
                labeled_urls=labeled_urls,
                labeled_file_ids=labeled_file_ids,
                detected_hearing_fields=detected_hearing,
            )

        # セッションなし → 新規リクエスト
        if not has_active_session:
            return ParsedMessage(
                message_type=MessageType.NEW_REQUEST,
                raw_text=text,
                body_text=body,
                urls=urls,
                file_ids=fids,
                labeled_urls=labeled_urls,
                labeled_file_ids=labeled_file_ids,
                detected_hearing_fields=detected_hearing,
            )

        # COLLECTING_INPUT or ERROR状態で追加情報待ち → 追加情報
        if session_status in ("COLLECTING_INPUT", "ERROR"):
            return ParsedMessage(
                message_type=MessageType.ADDITIONAL_INFO,
                raw_text=text,
                body_text=body,
                urls=urls,
                file_ids=fids,
                labeled_urls=labeled_urls,
                labeled_file_ids=labeled_file_ids,
                detected_hearing_fields=detected_hearing,
            )

        # AWAITING_REVISION状態 → 修正指示
        if session_status == "AWAITING_REVISION":
            return ParsedMessage(
                message_type=MessageType.REVISION,
                raw_text=text,
                body_text=body,
                urls=urls,
                file_ids=fids,
                labeled_urls=labeled_urls,
                labeled_file_ids=labeled_file_ids,
                detected_hearing_fields=detected_hearing,
            )

        # その他 → UNKNOWN
        logger.warning(
            "メッセージ種別を判定できません: status=%s, text=%s",
            session_status, text[:50]
        )
        return ParsedMessage(
            message_type=MessageType.UNKNOWN,
            raw_text=text,
            body_text=body,
            urls=urls,
            file_ids=fids,
            labeled_urls=labeled_urls,
            labeled_file_ids=labeled_file_ids,
            detected_hearing_fields=detected_hearing,
        )

    def _is_completion(self, body: str, session_status: str) -> bool:
        """完了メッセージかどうかを判定する"""
        # 修正中 or 修正待ちのときのみ完了を受け付ける
        if session_status not in ("AWAITING_REVISION", "SELECTED"):
            return False
        normalized = body.strip().lower()
        return normalized in [kw.lower() for kw in self.completion_keywords]

    def _extract_selection(self, body: str) -> Optional[int]:
        """案選択の数字を抽出する（1, 2, 3のいずれか）"""
        normalized = body.translate(self._fullwidth_map)
        match = self._selection_pattern.match(normalized)
        if match:
            # マッチしたグループから数字を取得
            for group in match.groups():
                if group is not None:
                    return int(group)
        return None

    def _strip_chatwork_tags(self, text: str) -> str:
        """
        Chatwork特殊タグを除去する。
        リプライタグ[rp aid=...]、メンション[To:XXX]、
        infoタグ[info]...[/info]などを除去し、本文だけを返す。
        """
        cleaned = self._chatwork_tag_pattern.sub("", text)
        return cleaned.strip()

    def _extract_urls(self, text: str) -> list[str]:
        """テキストからURLを全て抽出する"""
        return self._url_pattern.findall(text)

    def _remove_urls(self, text: str) -> str:
        """テキストからURLを除去した本文を返す"""
        return self._url_pattern.sub("", text).strip()

    def _extract_labeled_urls(self, text: str) -> dict:
        """
        ラベル付きURLを抽出する。
        例: 「商品LP: https://...」→ {"product_lp": "https://..."}
             「記事LP: https://...」→ {"article_lp": "https://..."}
        """
        result = {}
        patterns = [
            ("product_lp",  r'(?:商品LP|商品lp|商品ページ|LP|lp)[：:]\s*(https?://[^\s\]）》」』\)>]+)'),
            ("article_lp",  r'(?:記事LP|記事lp|記事ページ|記事)[：:]\s*(https?://[^\s\]）》」』\)>]+)'),
        ]
        for key, pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                result[key] = match.group(1).strip()
        return result

    def _extract_labeled_file_ids(self, text: str, file_ids: list[str]) -> dict:
        """
        ラベル付きファイルIDを分類する。
        「商品画像:」直後の[preview id=XXX]を product_image、
        「競合バナー:」直後を competitor として返す。
        file_ids は webhook から渡された全ファイルIDリスト。
        """
        result = {}

        # 「商品画像」ラベル直後のpreview idを取得
        product_pattern = re.search(
            r'(?:商品画像|商品PNG|商品画像PNG|自社画像)[：:\s]*.*?\[preview\s+id=(\d+)',
            text, re.IGNORECASE | re.DOTALL
        )
        if product_pattern:
            result["product_image"] = product_pattern.group(1)

        # 「競合バナー」ラベル直後のpreview idを取得
        competitor_pattern = re.search(
            r'(?:競合バナー|競合|他社バナー)[：:\s]*.*?\[preview\s+id=(\d+)',
            text, re.IGNORECASE | re.DOTALL
        )
        if competitor_pattern:
            result["competitor"] = competitor_pattern.group(1)

        # ラベルで分類されなかったfile_idはcompetitorとして扱う（既存動作との後方互換）
        classified_ids = set(result.values())
        for fid in file_ids:
            if fid not in classified_ids:
                result.setdefault("competitor_unclassified", [])
                result["competitor_unclassified"].append(fid)

        return result

    def _extract_hearing_fields(self, text: str) -> dict:
        """
        ヒアリング4項目をラベルパターンで抽出する。
        返り値: {"target_audience": "...", "appeal_points": "...",
                 "banner_catchcopy": "...", "colors_atmosphere": "..."}
        """
        result = {}

        patterns = {
            "target_audience": [
                r'(?:ターゲット層|ターゲット|対象)[：:]\s*(.+?)(?=\n(?:訴求|バナーテキスト|使用カラー|カラー|雰囲気)|$)',
                r'ターゲット[：:]\s*(.+)',
            ],
            "appeal_points": [
                r'(?:訴求ポイント|訴求|キャンペーン目的)[：:]\s*(.+?)(?=\n(?:バナーテキスト|使用カラー|カラー|雰囲気|ターゲット)|$)',
                r'訴求[：:]\s*(.+)',
            ],
            "banner_catchcopy": [
                r'(?:バナーテキスト|バナーキャッチコピー|キャッチコピー|コピー)[：:]\s*(.+?)(?=\n(?:使用カラー|カラー|雰囲気|ターゲット|訴求)|$)',
                r'バナーテキスト[：:]\s*(.+)',
            ],
            "colors_atmosphere": [
                r'(?:使用カラー|NGカラー|カラー|雰囲気|カラー・雰囲気)[：:]\s*(.+?)(?=\n(?:ターゲット|訴求|バナーテキスト)|$)',
                r'カラー[：:]\s*(.+)',
            ],
        }

        for field_key, field_patterns in patterns.items():
            for pattern in field_patterns:
                match = re.search(pattern, text, re.MULTILINE | re.DOTALL)
                if match:
                    value = match.group(1).strip()
                    # 改行で区切られた最初の部分のみ取得（複数行になる場合）
                    value = value.split('\n')[0].strip()
                    if value:
                        result[field_key] = value
                        break

        return result

        
