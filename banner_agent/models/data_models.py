"""
データモデル定義
セッション、バナー案、修正履歴などの構造を定義する。
全データはJSON形式で永続化される。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum
from typing import Optional


class SessionStatus(str, Enum):
    """セッションの状態遷移を表すEnum"""
    INIT = "INIT"
    COLLECTING_INPUT = "COLLECTING_INPUT"
    ANALYZING = "ANALYZING"
    GENERATING_PROPOSALS = "GENERATING_PROPOSALS"
    AWAITING_SELECTION = "AWAITING_SELECTION"
    SELECTED = "SELECTED"
    AWAITING_REVISION = "AWAITING_REVISION"
    REVISING = "REVISING"
    AWAITING_HEARING = "AWAITING_HEARING"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    COMPLETED = "COMPLETED"
    ERROR = "ERROR"


@dataclass
class BannerProposal:
    """バナー1案分のデータ"""
    id: int
    # Gemini APIに渡した画像生成プロンプト
    prompt: str
    # 生成画像のローカルファイルパス
    image_path: str
    # この案の設計意図（Claude APIが生成）
    design_intent: str

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> BannerProposal:
        return cls(**data)


@dataclass
class RevisionEntry:
    """修正1回分の履歴"""
    revision_number: int
    # 人の修正指示テキスト
    instruction: str
    # 修正後にGeminiに渡したプロンプト
    prompt: str
    # 修正後の画像ファイルパス
    image_path: str
    # この修正で維持した要素
    maintained_elements: str
    # この修正で変更した要素
    changed_elements: str
    created_at: str = ""

    def __post_init__(self):
        if not self.created_at:
            self.created_at = datetime.now().isoformat()

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> RevisionEntry:
        return cls(**data)


@dataclass
class Session:
    """
    案件1件分のセッションデータ。
    全ての入力・分析結果・生成履歴を保持し、
    修正時にフルコンテキストを再構成できるようにする。
    """
    session_id: str
    status: str = SessionStatus.INIT.value
    created_at: str = ""
    updated_at: str = ""

    # --- 入力データ ---
    # 人の初回指示テキスト全文
    original_instruction: str = ""
    # 商材データ（Chatworkメッセージ内テキスト）
    product_data: str = ""
    # 人が指定したバナー上のテキスト（キャッチコピー等）
    banner_text: str = ""

    # --- 構造化URL ---
    product_lp_url: str = ""
    article_lp_url: str = ""

    # --- 商品PNG ---
    product_image_path: str = ""
    product_image_base64: str = ""

    # --- ヒアリング4項目 ---
    target_audience: str = ""
    appeal_points: str = ""
    banner_catchcopy: str = ""
    colors_atmosphere: str = ""

    # --- ヒアリング管理 ---
    pending_hearing_fields: list[str] = field(default_factory=list)

    # --- 参考素材 ---
    # 参考素材のURL一覧
    reference_urls: list[str] = field(default_factory=list)
    # Claude APIによる参考素材の分析結果
    reference_analysis: str = ""

    # --- 競合バナー ---
    # 競合バナーのURL一覧
    competitor_urls: list[str] = field(default_factory=list)
    # Chatworkからダウンロードした競合バナーのローカルパス
    competitor_local_paths: list[str] = field(default_factory=list)
    # Claude APIによる競合バナーの分析結果
    competitor_analysis: str = ""

    # --- 3案生成 ---
    proposals: list[BannerProposal] = field(default_factory=list)

    # --- 選択 ---
    selected_proposal_id: Optional[int] = None

    # --- 修正 ---
    revision_history: list[RevisionEntry] = field(default_factory=list)
    revision_count: int = 0
    max_revisions: int = 3

    # --- 最終出力 ---
    final_image_path: Optional[str] = None

    def __post_init__(self):
        now = datetime.now().isoformat()
        if not self.created_at:
            self.created_at = now
        if not self.updated_at:
            self.updated_at = now

    def update_status(self, new_status: SessionStatus) -> None:
        """状態を更新し、更新日時を記録する"""
        self.status = new_status.value
        self.updated_at = datetime.now().isoformat()

    def get_selected_proposal(self) -> Optional[BannerProposal]:
        """選択された案を取得する"""
        if self.selected_proposal_id is None:
            return None
        for p in self.proposals:
            if p.id == self.selected_proposal_id:
                return p
        return None

    def can_revise(self) -> bool:
        """修正可能かどうかを判定する"""
        return self.revision_count < self.max_revisions

    def get_latest_image_path(self) -> Optional[str]:
        """最新の画像パスを取得する（修正履歴があればその最後、なければ選択案）"""
        if self.revision_history:
            return self.revision_history[-1].image_path
        selected = self.get_selected_proposal()
        if selected:
            return selected.image_path
        return None

    def to_dict(self) -> dict:
        """JSON保存用にdictに変換する"""
        data = {
            "session_id": self.session_id,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "original_instruction": self.original_instruction,
            "product_data": self.product_data,
            "banner_text": self.banner_text,
            "product_lp_url": self.product_lp_url,
            "article_lp_url": self.article_lp_url,
            "product_image_path": self.product_image_path,
            "product_image_base64": self.product_image_base64,
            "target_audience": self.target_audience,
            "appeal_points": self.appeal_points,
            "banner_catchcopy": self.banner_catchcopy,
            "colors_atmosphere": self.colors_atmosphere,
            "pending_hearing_fields": self.pending_hearing_fields,
            "reference_urls": self.reference_urls,
            "reference_analysis": self.reference_analysis,
            "competitor_urls": self.competitor_urls,
            "competitor_local_paths": self.competitor_local_paths,
            "competitor_analysis": self.competitor_analysis,
            "proposals": [p.to_dict() for p in self.proposals],
            "selected_proposal_id": self.selected_proposal_id,
            "revision_history": [r.to_dict() for r in self.revision_history],
            "revision_count": self.revision_count,
            "max_revisions": self.max_revisions,
            "final_image_path": self.final_image_path,
        }
        return data

    @classmethod
    def from_dict(cls, data: dict) -> Session:
        """dictからSessionを復元する"""
        proposals = [BannerProposal.from_dict(p) for p in data.get("proposals", [])]
        revisions = [RevisionEntry.from_dict(r) for r in data.get("revision_history", [])]

        return cls(
            session_id=data["session_id"],
            status=data.get("status", SessionStatus.INIT.value),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
            original_instruction=data.get("original_instruction", ""),
            product_data=data.get("product_data", ""),
            banner_text=data.get("banner_text", ""),
            product_lp_url=data.get("product_lp_url", ""),
            article_lp_url=data.get("article_lp_url", ""),
            product_image_path=data.get("product_image_path", ""),
            product_image_base64=data.get("product_image_base64", ""),
            target_audience=data.get("target_audience", ""),
            appeal_points=data.get("appeal_points", ""),
            banner_catchcopy=data.get("banner_catchcopy", ""),
            colors_atmosphere=data.get("colors_atmosphere", ""),
            pending_hearing_fields=data.get("pending_hearing_fields", []),
            reference_urls=data.get("reference_urls", []),
            reference_analysis=data.get("reference_analysis", ""),
            competitor_urls=data.get("competitor_urls", []),
            competitor_local_paths=data.get("competitor_local_paths", []),
            competitor_analysis=data.get("competitor_analysis", ""),
            proposals=proposals,
            selected_proposal_id=data.get("selected_proposal_id"),
            revision_history=revisions,
            revision_count=data.get("revision_count", 0),
            max_revisions=data.get("max_revisions", 3),
            final_image_path=data.get("final_image_path"),
        )

    def to_json(self) -> str:
        """JSON文字列に変換する"""
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, json_str: str) -> Session:
        """JSON文字列からSessionを復元する"""
        data = json.loads(json_str)
        return cls.from_dict(data)
