"""
コンテキスト再統合モジュール
修正時に、セッション内の全データを統合したフルコンテキストを構築する。
これにより、修正を重ねても過去の情報を読み落とさない。

統合するデータ:
1. 初回依頼内容
2. 商材データ
3. 参考素材URLの解析結果
4. 競合他社バナーの分析結果
5. 初回に生成した3案の設計意図
6. 人が選んだ案
7. これまでの修正履歴（全件）
8. 最新の修正指示
9. 維持すべき要素（前回から継続）
10. 変更してよい要素
"""

import logging

from models.data_models import Session

logger = logging.getLogger(__name__)


class ContextBuilder:
    """修正時のフルコンテキスト構築を担当する"""

    def build_full_context(
        self,
        session: Session,
        latest_revision_instruction: str,
    ) -> str:
        """
        セッションの全データと最新の修正指示を統合した
        フルコンテキストテキストを構築する。

        Args:
            session: 現在のセッション（全履歴を含む）
            latest_revision_instruction: 人が送った最新の修正指示テキスト

        Returns:
            統合されたフルコンテキストテキスト
        """
        logger.info(
            "フルコンテキスト構築開始 (session=%s, revision=%d)",
            session.session_id, session.revision_count + 1
        )

        sections = []

        # 1. 初回依頼内容
        sections.append(self._section(
            "1. 初回依頼内容",
            session.original_instruction
        ))

        # 2. 商材データ
        sections.append(self._section(
            "2. 商材データ",
            session.product_data
        ))

        # 3. バナー上のテキスト（変更不可）
        sections.append(self._section(
            "3. バナー上のテキスト（変更不可）",
            session.banner_text
        ))

        # 3a. 構造化入力データ（商品LP・記事LP・商品画像）
        structured_data = ""
        if session.product_lp_url:
            structured_data += f"商品LP URL: {session.product_lp_url}\n"
        if session.article_lp_url:
            structured_data += f"記事LP URL: {session.article_lp_url}\n"
        if session.product_image_path:
            structured_data += f"商品画像パス: {session.product_image_path}\n"
        if structured_data:
            sections.append(self._section(
                "3a. 構造化入力データ（商品LP・記事LP・商品画像）",
                structured_data.strip()
            ))

        # 3b. ヒアリング情報（デザイン要件）
        hearing_data = ""
        if session.target_audience:
            hearing_data += f"ターゲット層: {session.target_audience}\n"
        if session.appeal_points:
            hearing_data += f"訴求ポイント: {session.appeal_points}\n"
        if session.banner_catchcopy:
            hearing_data += f"バナーテキスト・キャッチコピー: {session.banner_catchcopy}\n"
        if session.colors_atmosphere:
            hearing_data += f"使用カラー・雰囲気: {session.colors_atmosphere}\n"
        if hearing_data:
            sections.append(self._section(
                "3b. ヒアリング情報（デザイン要件）",
                hearing_data.strip()
            ))

        # 4. 参考素材URLの解析結果
        ref_text = session.reference_analysis
        if session.reference_urls:
            ref_text = f"参照URL: {', '.join(session.reference_urls)}\n\n{ref_text}"
        sections.append(self._section(
            "4. 参考素材URLの解析結果",
            ref_text
        ))

        # 5. 競合他社バナーの分析結果
        comp_text = session.competitor_analysis
        if session.competitor_urls:
            comp_text = f"競合URL: {', '.join(session.competitor_urls)}\n\n{comp_text}"
        sections.append(self._section(
            "5. 競合他社バナーの分析結果",
            comp_text
        ))

        # 6. 初回に生成した3案の設計意図
        proposals_text = ""
        for p in session.proposals:
            proposals_text += f"案{p.id}: {p.design_intent}\n"
        sections.append(self._section(
            "6. 初回に生成した3案の設計意図",
            proposals_text
        ))

        # 7. 人が選んだ案
        selected = session.get_selected_proposal()
        if selected:
            selected_text = (
                f"選択された案: 案{selected.id}\n"
                f"設計意図: {selected.design_intent}\n"
                f"画像生成プロンプト: {selected.prompt}"
            )
        else:
            selected_text = "（未選択）"
        sections.append(self._section(
            "7. 人が選んだ案",
            selected_text
        ))

        # 8. これまでの修正履歴（全件）
        if session.revision_history:
            history_text = ""
            for rev in session.revision_history:
                history_text += (
                    f"--- 修正{rev.revision_number}回目 ---\n"
                    f"修正指示: {rev.instruction}\n"
                    f"維持した要素: {rev.maintained_elements}\n"
                    f"変更した要素: {rev.changed_elements}\n"
                    f"使用プロンプト: {rev.prompt}\n\n"
                )
        else:
            history_text = "（まだ修正なし — 初回修正）"
        sections.append(self._section(
            "8. これまでの修正履歴",
            history_text
        ))

        # 9. 最新の修正指示
        sections.append(self._section(
            "9. 最新の修正指示（今回対応する内容）",
            latest_revision_instruction
        ))

        # 10. 維持すべき要素と変更してよい要素
        preserve_text = self._build_preserve_guidance(session, latest_revision_instruction)
        sections.append(self._section(
            "10. 修正の方針（維持すべき要素と変更してよい要素）",
            preserve_text
        ))

        full_context = "\n".join(sections)
        logger.info("フルコンテキスト構築完了 (%d chars)", len(full_context))
        return full_context

    def _section(self, title: str, content: str) -> str:
        """セクションをフォーマットする"""
        separator = "=" * 50
        return f"{separator}\n【{title}】\n{separator}\n{content}\n"

    def _build_preserve_guidance(
        self, session: Session, latest_instruction: str
    ) -> str:
        """
        前回の修正で維持・変更した要素をもとに、
        今回の修正方針ガイダンスを構築する。
        """
        guidance = (
            "以下の方針に従って修正してください:\n"
            "- 最新の修正指示で言及された要素のみを変更してください\n"
            "- 言及されていない要素は前回の状態を維持してください\n"
            "- バナー上のテキスト（キャッチコピー等）は"
            "ユーザー指定のものを変更しないでください\n"
        )

        # 前回の修正があれば、その維持・変更情報を参考として含める
        if session.revision_history:
            last_rev = session.revision_history[-1]
            if last_rev.maintained_elements:
                guidance += f"\n前回維持した要素: {last_rev.maintained_elements}"
            if last_rev.changed_elements:
                guidance += f"\n前回変更した要素: {last_rev.changed_elements}"

        return guidance
