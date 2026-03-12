"""
ワークフローエンジン
メッセージ受信から画像生成・修正・完了までの全体制御を担当する。
各モジュールを組み合わせ、セッション状態に応じた処理分岐を行う。
"""

import base64
import logging
import os

from analyzers.content_analyzer import ContentAnalyzer
from analyzers.message_parser import MessageParser, MessageType, ParsedMessage
from analyzers.url_fetcher import UrlFetcher
from chatwork.client import ChatworkClient
from generators.image_generator import ImageGenerator
from generators.prompt_builder import PromptBuilder
from models.data_models import (
    BannerProposal,
    RevisionEntry,
    Session,
    SessionStatus,
)
from output.file_manager import FileManager
from workflow.context_builder import ContextBuilder
from workflow.session_manager import SessionManager

logger = logging.getLogger(__name__)


class WorkflowEngine:
    """ワークフロー全体を制御するオーケストレーター"""

    # ヒアリング必須4項目のラベル定義（表示用）
    HEARING_FIELD_LABELS = {
        "target_audience":   "ターゲット層（年齢・性別・属性）",
        "appeal_points":     "訴求ポイント・キャンペーン目的",
        "banner_catchcopy":  "バナーテキスト・キャッチコピー",
        "colors_atmosphere": "使用カラー・NGカラー・雰囲気",
    }

    def __init__(self, config: dict):
        """
        Args:
            config: settings.yamlから読み込んだ設定dict
        """
        self.config = config

        # 各モジュールの初期化
        self.chatwork = ChatworkClient(
            api_token=config["chatwork"]["api_token"],
            room_id=config["chatwork"]["room_id"],
        )
        self.parser = MessageParser(
            completion_keywords=config["revision"]["completion_keywords"],
        )
        self.url_fetcher = UrlFetcher(
            save_dir=os.path.join(config["output"]["base_dir"], "downloads"),
        )
        self.analyzer = ContentAnalyzer(
            api_key=config["claude"]["api_key"],
            model=config["claude"]["model"],
            max_tokens=config["claude"]["max_tokens"],
        )
        self.prompt_builder = PromptBuilder(
            api_key=config["claude"]["api_key"],
            model=config["claude"]["model"],
            max_tokens=config["claude"]["max_tokens"],
        )
        self.image_generator = ImageGenerator(
            api_key=config["gemini"]["api_key"],
            model=config["gemini"]["model"],
        )
        self.session_manager = SessionManager(
            session_dir=config["output"]["session_dir"],
            max_revisions=config["revision"]["max_count"],
        )
        self.context_builder = ContextBuilder()
        self.file_manager = FileManager(
            base_dir=config["output"]["base_dir"],
        )

        # バナー仕様
        self.banner_width = config["banner"]["width"]
        self.banner_height = config["banner"]["height"]
        self.proposal_count = config["banner"]["proposal_count"]

    def handle_message(self, message_text: str, file_ids: list[str] = None) -> None:
        """
        Webhook経由で受信したメッセージを処理する。
        セッション状態に応じて適切な処理を実行する。
        """
        logger.info("メッセージ受信: %s", message_text[:100])

        # アクティブセッションの取得
        session = self.session_manager.get_active_session()
        has_active = session is not None
        status = session.status if session else ""

        # メッセージ解析
        parsed = self.parser.parse(
            message_text=message_text,
            has_active_session=has_active,
            session_status=status,
            file_ids=file_ids,
        )

        logger.info("メッセージ種別: %s", parsed.message_type)

        # メッセージ種別に応じた処理分岐
        try:
            if parsed.message_type == MessageType.NEW_REQUEST:
                self._handle_new_request(parsed)
            elif parsed.message_type == MessageType.HEARING_RESPONSE:
                self._handle_hearing_response(session, parsed)
            elif parsed.message_type == MessageType.GENERATION_CONFIRM:
                self._handle_generation_confirm(session, parsed)
            elif parsed.message_type == MessageType.SELECTION:
                self._handle_selection(session, parsed)
            elif parsed.message_type == MessageType.REVISION:
                self._handle_revision(session, parsed)
            elif parsed.message_type == MessageType.COMPLETION:
                self._handle_completion(session)
            elif parsed.message_type == MessageType.ADDITIONAL_INFO:
                self._handle_additional_info(session, parsed)
            else:
                self._handle_unknown(session, parsed)

        except Exception as e:
            logger.exception("処理中にエラーが発生: %s", e)
            self._notify_error(session, str(e))

    # =========================================================
    # 新規リクエスト処理
    # =========================================================
    def _handle_new_request(self, parsed: ParsedMessage) -> None:
        """初回のバナー作成指示を処理する"""
        # セッション作成
        session = self.session_manager.create_session()
        session.original_instruction = parsed.raw_text
        session.banner_text = self._extract_banner_text(parsed.body_text)
        session.product_data = self._extract_product_data(parsed.body_text)
        session.update_status(SessionStatus.COLLECTING_INPUT)

        # ラベル付きURLを振り分け
        if parsed.labeled_urls.get("product_lp"):
            session.product_lp_url = parsed.labeled_urls["product_lp"]
        if parsed.labeled_urls.get("article_lp"):
            session.article_lp_url = parsed.labeled_urls["article_lp"]

        # ヒアリングフィールドを事前抽出してセッションに格納
        self._apply_hearing_fields(session, parsed.detected_hearing_fields)

        self.session_manager.save_session(session)

        # ヒアリング不足項目を検出
        missing = self._detect_missing_hearing_fields(session)
        if missing:
            # 不足あり → AWAITING_HEARINGに移行して質問を送信
            session.pending_hearing_fields = missing
            session.update_status(SessionStatus.AWAITING_HEARING)
            self.session_manager.save_session(session)
            question_msg = self._build_hearing_question_message(missing)
            self.chatwork.send_message(question_msg)
            return

        # 全情報あり → 通常フローへ
        self.chatwork.send_message(
            "バナー作成を開始します。入力情報を分析中です...\n"
            "（しばらくお待ちください）"
        )

        # URL取得・分析（ラベル付き含む）
        failed_urls = self._process_urls_structured(session, parsed.urls, parsed.labeled_urls)

        # ファイルID処理（Chatworkにアップロードされた競合バナー・商品画像）
        self._process_file_ids_labeled(session, parsed.labeled_file_ids, parsed.file_ids)

        # URL取得失敗があればエラー通知して待機
        if failed_urls:
            error_msg = "以下のURLを取得できませんでした。代替URLを送信してください:\n"
            for url, error in failed_urls:
                error_msg += f"- {url}: {error}\n"
            session.update_status(SessionStatus.ERROR)
            self.session_manager.save_session(session)
            self.chatwork.send_message(error_msg)
            return

        # 分析フェーズ
        self._run_analysis(session)

        # 3案生成フェーズ
        self._generate_proposals(session)

    # =========================================================
    # URL処理
    # =========================================================
    def _process_urls(
        self, session: Session, urls: list[str]
    ) -> list[tuple[str, str]]:
        """
        URLからコンテンツを取得し、参考素材/競合バナーに振り分ける。
        失敗したURLのリストを返す。（後方互換用）
        """
        return self._process_urls_structured(session, urls, {})

    def _process_urls_structured(
        self,
        session: Session,
        all_urls: list[str],
        labeled_urls: dict,
    ) -> list[tuple[str, str]]:
        """
        URLからコンテンツを取得し、roleを付与して参考素材/競合バナーに振り分ける。
        labeled_urlsのURLにはroleを付与し、残りのURLはコンテンツタイプで自動判定する。

        Returns:
            失敗したURLのリスト [(url, error_message), ...]
        """
        failed = []

        # ラベル付きURLを逆引きマップ（url → role）に変換
        url_to_role = {}
        for role_key, url in labeled_urls.items():
            url_to_role[url] = role_key

        # 全URLを処理（重複を除く）
        processed_urls = set()
        urls_to_process = list(all_urls)

        # ラベル付きURLも確実に含める
        for url in labeled_urls.values():
            if url and url not in urls_to_process:
                urls_to_process.append(url)

        for url in urls_to_process:
            if url in processed_urls:
                continue
            processed_urls.add(url)

            result = self.url_fetcher.fetch(url)
            result.role = url_to_role.get(url, "")

            if not result.success:
                failed.append((url, result.error_message))
                continue

            # roleに応じてセッションフィールドに振り分け
            if result.role == "product_lp":
                session.product_lp_url = url
                session.reference_urls.append(url)
            elif result.role == "article_lp":
                session.article_lp_url = url
                session.reference_urls.append(url)
            elif result.content_type == "image":
                session.competitor_urls.append(url)
                session.competitor_local_paths.append(result.image_path)
            else:
                session.reference_urls.append(url)

            # 取得結果をセッションに一時保存（分析で使用）
            if not hasattr(session, '_fetch_results'):
                session._fetch_results = []
            session._fetch_results.append(result)

        self.session_manager.save_session(session)
        return failed

    def _process_file_ids(self, session: Session, file_ids: list[str]) -> None:
        """Chatworkにアップロードされたファイルをダウンロードする（後方互換用）"""
        self._process_file_ids_labeled(session, {}, file_ids)

    def _process_file_ids_labeled(
        self,
        session: Session,
        labeled_file_ids: dict,
        all_file_ids: list[str],
    ) -> None:
        """
        ラベル付きファイルIDを処理する。
        product_image ラベルがあれば商品画像として保存、
        それ以外は競合バナーとして扱う。
        """
        competitor_dir = self.file_manager.get_session_dir(session.session_id, "competitors")
        product_dir = self.file_manager.get_session_dir(session.session_id, "product")

        processed_ids = set()

        # 商品画像（product_image ラベル）の処理
        product_image_id = labeled_file_ids.get("product_image")
        if product_image_id:
            processed_ids.add(product_image_id)
            local_path = self.chatwork.download_file(product_image_id, product_dir)
            if local_path:
                session.product_image_path = local_path
                img_b64 = self._file_to_base64(local_path)
                if img_b64:
                    session.product_image_base64 = img_b64

        # 競合バナー（competitor ラベル）の処理
        competitor_id = labeled_file_ids.get("competitor")
        if competitor_id and competitor_id not in processed_ids:
            processed_ids.add(competitor_id)
            local_path = self.chatwork.download_file(competitor_id, competitor_dir)
            if local_path:
                session.competitor_local_paths.append(local_path)

        # ラベル未分類の競合バナー
        for fid in labeled_file_ids.get("competitor_unclassified", []):
            if fid not in processed_ids:
                processed_ids.add(fid)
                local_path = self.chatwork.download_file(fid, competitor_dir)
                if local_path:
                    session.competitor_local_paths.append(local_path)

        # 全file_idから未処理のものを競合バナーとして処理
        for fid in all_file_ids:
            if fid not in processed_ids:
                processed_ids.add(fid)
                local_path = self.chatwork.download_file(fid, competitor_dir)
                if local_path:
                    session.competitor_local_paths.append(local_path)

        self.session_manager.save_session(session)

    # =========================================================
    # 分析フェーズ
    # =========================================================
    def _run_analysis(self, session: Session) -> None:
        """参考素材・商品画像・競合バナーをClaude APIで分析する"""
        session.update_status(SessionStatus.ANALYZING)
        self.session_manager.save_session(session)

        self.chatwork.send_message("参考素材と競合バナーを分析中です...")

        # 参考素材分析（roleに応じてプロンプトを切り替え）
        ref_results = []
        fetch_results = getattr(session, '_fetch_results', [])
        for result in fetch_results:
            if result.content_type == "html":
                # roleを渡してrole別分析プロンプトを使用
                role = result.role if result.role in ("product_lp", "article_lp") else "reference"
                analysis = self.analyzer.analyze_reference_url(
                    url=result.url,
                    text_content=result.text_content,
                    page_title=result.page_title,
                    content_type="html",
                    role=role,
                )
                role_label = {"product_lp": "商品LP", "article_lp": "記事LP"}.get(role, "参考素材")
                ref_results.append(f"[{role_label}] URL: {result.url}\n{analysis}")

        # 商品PNG画像分析（product_image_base64がある場合）
        if session.product_image_base64:
            product_analysis = self.analyzer.analyze_product_image(
                image_base64=session.product_image_base64,
                source_info=session.product_image_path or "商品画像",
            )
            ref_results.insert(0, f"[商品PNG分析]\n{product_analysis}")

        if ref_results:
            session.reference_analysis = "\n\n---\n\n".join(ref_results)

        # 競合バナー分析
        comp_results = []
        for result in fetch_results:
            if result.content_type == "image" and result.image_base64:
                analysis = self.analyzer.analyze_competitor_banner(
                    image_base64=result.image_base64,
                    source_info=result.url,
                )
                comp_results.append(f"画像: {result.url}\n{analysis}")

        # ローカルファイルの競合バナーも分析（商品画像は除外）
        for local_path in session.competitor_local_paths:
            if local_path == session.product_image_path:
                continue  # 商品画像は競合分析対象外
            if not any(local_path == r.image_path for r in fetch_results if r.content_type == "image"):
                img_b64 = self._file_to_base64(local_path)
                if img_b64:
                    analysis = self.analyzer.analyze_competitor_banner(
                        image_base64=img_b64,
                        source_info=local_path,
                    )
                    comp_results.append(f"ファイル: {local_path}\n{analysis}")

        if comp_results:
            session.competitor_analysis = "\n\n---\n\n".join(comp_results)

        # 一時データを削除
        if hasattr(session, '_fetch_results'):
            del session._fetch_results

        self.session_manager.save_session(session)

    # =========================================================
    # 3案生成フェーズ
    # =========================================================
    def _generate_proposals(self, session: Session) -> None:
        """3案分のプロンプトを生成し、画像を生成する"""
        session.update_status(SessionStatus.GENERATING_PROPOSALS)
        self.session_manager.save_session(session)

        self.chatwork.send_message("3案のバナーを生成中です...\n（画像生成に時間がかかります）")

        # Claude APIでプロンプト構築
        # banner_catchcopy が設定されていればそちらを優先、なければ banner_text を使用
        effective_banner_text = session.banner_catchcopy or session.banner_text
        prompt_data_list = self.prompt_builder.build_initial_prompts(
            instruction=session.original_instruction,
            product_data=session.product_data,
            banner_text=effective_banner_text,
            reference_analysis=session.reference_analysis,
            competitor_analysis=session.competitor_analysis,
            banner_width=self.banner_width,
            banner_height=self.banner_height,
            proposal_count=self.proposal_count,
            target_audience=session.target_audience,
            appeal_points=session.appeal_points,
            colors_atmosphere=session.colors_atmosphere,
            product_lp_url=session.product_lp_url,
            article_lp_url=session.article_lp_url,
        )

        # 画像生成
        save_dir = self.file_manager.get_session_dir(session.session_id, "proposals")
        proposals = []

        for i, data in enumerate(prompt_data_list, 1):
            prompt = data.get("prompt", "")
            design_intent = data.get("design_intent", "")

            save_path = os.path.join(save_dir, f"proposal_{i}.png")
            image_path = self.image_generator.generate(
                prompt=prompt,
                save_path=save_path,
                width=self.banner_width,
                height=self.banner_height,
            )

            proposal = BannerProposal(
                id=i,
                prompt=prompt,
                image_path=image_path or "",
                design_intent=design_intent,
            )
            proposals.append(proposal)

        session.proposals = proposals
        session.update_status(SessionStatus.AWAITING_SELECTION)
        self.session_manager.save_session(session)

        # 3案をChatworkに投稿
        self._post_proposals(session)

    def _post_proposals(self, session: Session) -> None:
        """3案をChatworkに投稿する"""
        message = "バナー3案が完成しました！\n以下をご確認のうえ、番号で選んでください。\n\n"

        for p in session.proposals:
            message += f"【案{p.id}】\n設計意図: {p.design_intent}\n\n"

        message += "案を選ぶには「1」「2」「3」のいずれかを送信してください。"
        self.chatwork.send_message(message)

        # 画像ファイルもアップロード
        for p in session.proposals:
            if p.image_path and os.path.exists(p.image_path):
                self.chatwork.upload_file(
                    file_path=p.image_path,
                    message=f"案{p.id}",
                )

    # =========================================================
    # 案選択処理
    # =========================================================
    def _handle_selection(self, session: Session, parsed: ParsedMessage) -> None:
        """人が案を選択した時の処理"""
        selected_id = parsed.selected_number

        if not session or not session.proposals:
            self.chatwork.send_message("選択可能な案がありません。")
            return

        # 選択範囲チェック
        valid_ids = [p.id for p in session.proposals]
        if selected_id not in valid_ids:
            self.chatwork.send_message(
                f"案{selected_id}は存在しません。"
                f"{', '.join(str(i) for i in valid_ids)}のいずれかを送信してください。"
            )
            return

        session.selected_proposal_id = selected_id
        session.update_status(SessionStatus.AWAITING_REVISION)
        self.session_manager.save_session(session)

        selected = session.get_selected_proposal()
        remaining = session.max_revisions - session.revision_count

        self.chatwork.send_message(
            f"案{selected_id}を選択しました。\n\n"
            f"修正が必要な場合は修正指示を送信してください。\n"
            f"（修正は残り{remaining}回可能です）\n\n"
            f"修正不要の場合は「完了」と送信してください。"
        )

    # =========================================================
    # 修正処理
    # =========================================================
    def _handle_revision(self, session: Session, parsed: ParsedMessage) -> None:
        """修正指示を処理する"""
        if not session.can_revise():
            self.chatwork.send_message(
                f"修正回数の上限（{session.max_revisions}回）に達しています。\n"
                "最終版を出力します。"
            )
            self._handle_completion(session)
            return

        session.update_status(SessionStatus.REVISING)
        self.session_manager.save_session(session)

        remaining = session.max_revisions - session.revision_count - 1
        self.chatwork.send_message(
            f"修正指示を受け付けました。修正版を生成中です...\n"
            f"（修正後の残り回数: {remaining}回）"
        )

        # フルコンテキスト構築
        full_context = self.context_builder.build_full_context(
            session=session,
            latest_revision_instruction=parsed.raw_text,
        )

        # 修正プロンプト生成
        revision_data = self.prompt_builder.build_revision_prompt(full_context)
        revision_prompt = revision_data.get("prompt", "")
        maintained = revision_data.get("maintained_elements", "")
        changed = revision_data.get("changed_elements", "")
        design_intent = revision_data.get("design_intent", "")

        # 画像生成
        revision_num = session.revision_count + 1
        save_dir = self.file_manager.get_session_dir(session.session_id, "revisions")
        save_path = os.path.join(save_dir, f"revision_{revision_num}.png")

        image_path = self.image_generator.generate(
            prompt=revision_prompt,
            save_path=save_path,
            width=self.banner_width,
            height=self.banner_height,
        )

        # 修正履歴に追加
        entry = RevisionEntry(
            revision_number=revision_num,
            instruction=parsed.raw_text,
            prompt=revision_prompt,
            image_path=image_path or "",
            maintained_elements=maintained,
            changed_elements=changed,
        )
        session.revision_history.append(entry)
        session.revision_count = revision_num
        session.update_status(SessionStatus.AWAITING_REVISION)
        self.session_manager.save_session(session)

        # 結果をChatworkに投稿
        remaining = session.max_revisions - session.revision_count
        message = (
            f"修正版（{revision_num}回目）が完成しました。\n\n"
            f"変更した要素: {changed}\n"
            f"維持した要素: {maintained}\n\n"
        )

        if remaining > 0:
            message += (
                f"さらに修正が必要な場合は修正指示を送信してください。\n"
                f"（修正は残り{remaining}回可能です）\n\n"
                f"修正不要の場合は「完了」と送信してください。"
            )
        else:
            message += (
                "修正回数の上限に達しました。\n"
                "この画像を最終版として出力します。\n"
                "「完了」と送信してください。"
            )

        self.chatwork.send_message(message)

        if image_path and os.path.exists(image_path):
            self.chatwork.upload_file(
                file_path=image_path,
                message=f"修正版（{revision_num}回目）",
            )

    # =========================================================
    # 完了処理
    # =========================================================
    def _handle_completion(self, session: Session) -> None:
        """ワークフローを完了し、最終版PNGを出力する"""
        if not session:
            self.chatwork.send_message("アクティブなセッションがありません。")
            return

        latest_path = session.get_latest_image_path()
        if not latest_path:
            self.chatwork.send_message("生成済みの画像がありません。")
            return

        # 最終PNG保存
        final_path = self.file_manager.save_final(
            session_id=session.session_id,
            source_path=latest_path,
        )
        session.final_image_path = final_path
        self.session_manager.complete_session(session)

        self.chatwork.send_message(
            "バナー作成が完了しました！\n"
            f"最終版PNGを保存しました。\n\n"
            f"セッションID: {session.session_id}\n"
            f"修正回数: {session.revision_count}/{session.max_revisions}"
        )

        if final_path and os.path.exists(final_path):
            self.chatwork.upload_file(
                file_path=final_path,
                message="最終版バナー",
            )

    # =========================================================
    # ヒアリング処理
    # =========================================================
    def _handle_hearing_response(self, session: Session, parsed: ParsedMessage) -> None:
        """ヒアリング回答を受け取り、全項目揃ったらバナー生成を再開する"""
        if not session:
            return

        # 検出されたヒアリングフィールドをセッションに反映
        self._apply_hearing_fields(session, parsed.detected_hearing_fields)

        # 追加のラベル付きURL/ファイルも処理
        if parsed.labeled_urls.get("product_lp"):
            session.product_lp_url = parsed.labeled_urls["product_lp"]
        if parsed.labeled_urls.get("article_lp"):
            session.article_lp_url = parsed.labeled_urls["article_lp"]

        self.session_manager.save_session(session)

        # 不足項目を再チェック
        missing = self._detect_missing_hearing_fields(session)
        if missing:
            # まだ不足あり → 追加質問
            session.pending_hearing_fields = missing
            self.session_manager.save_session(session)
            question_msg = self._build_hearing_question_message(missing)
            self.chatwork.send_message(question_msg)
            return

        # 全揃い → 内容確認メッセージを送って生成開始を待つ
        confirm_msg = self._build_confirmation_message(session)
        session.update_status(SessionStatus.AWAITING_CONFIRMATION)
        self.session_manager.save_session(session)
        self.chatwork.send_message(confirm_msg)

    def _handle_generation_confirm(self, session: Session, parsed: ParsedMessage) -> None:
        """生成確認を受け取り、バナー生成を開始する"""
        if not session:
            return

        self.chatwork.send_message(
            "バナー作成を開始します。入力情報を分析中です...\n"
            "（しばらくお待ちください）"
        )

        # 商品LP・記事LPのURLを取得・分析（まだ未処理の場合）
        urls_to_fetch = []
        if session.product_lp_url and session.product_lp_url not in session.reference_urls:
            urls_to_fetch.append(session.product_lp_url)
        if session.article_lp_url and session.article_lp_url not in session.reference_urls:
            urls_to_fetch.append(session.article_lp_url)

        if urls_to_fetch:
            labeled = {}
            if session.product_lp_url in urls_to_fetch:
                labeled["product_lp"] = session.product_lp_url
            if session.article_lp_url in urls_to_fetch:
                labeled["article_lp"] = session.article_lp_url
            failed = self._process_urls_structured(session, urls_to_fetch, labeled)
            if failed:
                logger.warning("確認後のURL取得失敗: %s", failed)

        # 新規ファイルがあれば処理
        if parsed.file_ids or parsed.labeled_file_ids:
            self._process_file_ids_labeled(session, parsed.labeled_file_ids, parsed.file_ids)

        # 分析 → 生成
        self._run_analysis(session)
        self._generate_proposals(session)

    def _build_confirmation_message(self, session: Session) -> str:
        """収集した情報のサマリーを表示し、生成開始の確認を求めるメッセージを作成する"""
        lines = ["以下の内容でバナーを作成します。内容を確認して「はい」と送信してください。\n"]

        if session.target_audience:
            lines.append(f"ターゲット層: {session.target_audience}")
        if session.appeal_points:
            lines.append(f"訴求ポイント: {session.appeal_points}")
        effective_text = session.banner_catchcopy or session.banner_text
        if effective_text:
            lines.append(f"バナーテキスト: {effective_text}")
        if session.colors_atmosphere:
            lines.append(f"使用カラー・雰囲気: {session.colors_atmosphere}")
        if session.product_lp_url:
            lines.append(f"商品LP: {session.product_lp_url}")
        if session.article_lp_url:
            lines.append(f"記事LP: {session.article_lp_url}")
        if session.product_image_path:
            lines.append(f"商品画像: {os.path.basename(session.product_image_path)}")

        lines.append("\n「はい」→ 生成開始 / 修正したい場合は内容を送信してください。")
        return "\n".join(lines)

    def _detect_missing_hearing_fields(self, session: Session) -> list[str]:
        """未入力のヒアリングフィールド名リストを返す"""
        missing = []
        field_values = {
            "target_audience":   session.target_audience,
            "appeal_points":     session.appeal_points,
            "banner_catchcopy":  session.banner_catchcopy or session.banner_text,
            "colors_atmosphere": session.colors_atmosphere,
        }
        for field_key, value in field_values.items():
            if not value or not value.strip():
                missing.append(field_key)
        return missing

    def _build_hearing_question_message(self, missing_fields: list[str]) -> str:
        """不足ヒアリング項目を1通の質問メッセージにまとめる"""
        lines = [
            "バナー作成に必要な情報を教えてください。\n"
            "以下の項目に回答してください:\n"
        ]
        for i, field_key in enumerate(missing_fields, 1):
            label = self.HEARING_FIELD_LABELS.get(field_key, field_key)
            lines.append(f"{i}. {label}：")
        lines.append(
            "\n（例）\n"
            "ターゲット層：30代女性、美容意識高め\n"
            "訴求ポイント：初回限定50%オフ\n"
            "バナーテキスト：今だけ半額！\n"
            "使用カラー：ピンク・ゴールド、NGカラー：青"
        )
        return "\n".join(lines)

    def _apply_hearing_fields(self, session: Session, detected: dict) -> None:
        """検出されたヒアリングフィールドをセッションに反映する（既存値は上書きしない）"""
        if detected.get("target_audience") and not session.target_audience:
            session.target_audience = detected["target_audience"]
        if detected.get("appeal_points") and not session.appeal_points:
            session.appeal_points = detected["appeal_points"]
        if detected.get("banner_catchcopy") and not session.banner_catchcopy:
            session.banner_catchcopy = detected["banner_catchcopy"]
        if detected.get("colors_atmosphere") and not session.colors_atmosphere:
            session.colors_atmosphere = detected["colors_atmosphere"]

    # =========================================================
    # 追加情報処理
    # =========================================================
    def _handle_additional_info(self, session: Session, parsed: ParsedMessage) -> None:
        """URL取得失敗後の追加情報（代替URL等）を処理する"""
        if not session:
            return

        self.chatwork.send_message("追加情報を受け付けました。処理を再開します...")

        # 新しいURLがあれば処理
        if parsed.urls:
            failed = self._process_urls(session, parsed.urls)
            if failed:
                error_msg = "以下のURLも取得できませんでした:\n"
                for url, error in failed:
                    error_msg += f"- {url}: {error}\n"
                error_msg += "別のURLを送信してください。"
                self.chatwork.send_message(error_msg)
                return

        # 追加のファイルIDがあれば処理
        if parsed.file_ids:
            self._process_file_ids(session, parsed.file_ids)

        # 分析 → 3案生成へ進む
        self._run_analysis(session)
        self._generate_proposals(session)

    # =========================================================
    # 不明メッセージ処理
    # =========================================================
    def _handle_unknown(self, session: Session, parsed: ParsedMessage) -> None:
        """判定不能なメッセージへの対応"""
        if session:
            status_msg = {
                SessionStatus.AWAITING_SELECTION.value: (
                    "現在、案の選択を待っています。\n"
                    "「1」「2」「3」のいずれかを送信してください。"
                ),
                SessionStatus.AWAITING_REVISION.value: (
                    "現在、修正指示を待っています。\n"
                    "修正内容を送信するか、「完了」と送信してください。"
                ),
                SessionStatus.AWAITING_HEARING.value: (
                    "現在、ヒアリング情報の入力を待っています。\n"
                    "ターゲット層・訴求ポイント・バナーテキスト・使用カラーを送信してください。"
                ),
                SessionStatus.AWAITING_CONFIRMATION.value: (
                    "内容確認中です。\n"
                    "「はい」と送信するとバナー生成を開始します。\n"
                    "修正が必要な場合は修正内容を送信してください。"
                ),
            }
            msg = status_msg.get(
                session.status,
                "メッセージを認識できませんでした。\n指示内容を再度送信してください。"
            )
        else:
            msg = (
                "バナー作成の指示を送信してください。\n"
                "指示には以下を含めてください:\n"
                "- 作成したいバナーの概要\n"
                "- 商材データ\n"
                "- バナー上に表示するテキスト\n"
                "- 参考素材URL（任意）\n"
                "- 競合バナーURL/画像（任意）"
            )
        self.chatwork.send_message(msg)

    # =========================================================
    # ユーティリティ
    # =========================================================
    def _extract_banner_text(self, text: str) -> str:
        """
        メッセージからバナーテキスト（キャッチコピー等）を抽出する。
        「テキスト:」「コピー:」等のラベルがあればその後を抽出。
        なければメッセージ全体を返す（Claude APIで解釈させる）。
        """
        import re
        patterns = [
            r'(?:テキスト|キャッチコピー|コピー|文言)[：:]\s*(.+)',
            r'(?:バナーテキスト|表示テキスト)[：:]\s*(.+)',
        ]
        for pattern in patterns:
            match = re.search(pattern, text, re.MULTILINE)
            if match:
                return match.group(1).strip()
        return ""

    def _extract_product_data(self, text: str) -> str:
        """
        メッセージから商材データを抽出する。
        「商材:」「商品:」等のラベルがあればその後を抽出。
        なければメッセージ全体を商材データとして扱う。
        """
        import re
        patterns = [
            r'(?:商材データ|商材|商品情報|商品)[：:]\s*(.+?)(?=(?:参考|競合|テキスト|コピー|URL)[：:]|\Z)',
        ]
        for pattern in patterns:
            match = re.search(pattern, text, re.MULTILINE | re.DOTALL)
            if match:
                return match.group(1).strip()
        return text

    def _file_to_base64(self, file_path: str) -> str:
        """ローカルファイルをbase64エンコードする"""
        try:
            with open(file_path, "rb") as f:
                return base64.b64encode(f.read()).decode("utf-8")
        except OSError as e:
            logger.error("ファイル読込エラー: %s - %s", file_path, e)
            return ""

    def _notify_error(self, session: Session, error_message: str) -> None:
        """エラーをChatworkに通知し、セッションをエラー状態にする"""
        if session:
            session.update_status(SessionStatus.ERROR)
            self.session_manager.save_session(session)

        self.chatwork.send_message(
            f"処理中にエラーが発生しました:\n{error_message}\n\n"
            "もう一度指示を送信してください。"
        )
