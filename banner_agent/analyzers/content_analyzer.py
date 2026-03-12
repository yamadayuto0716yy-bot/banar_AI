"""
コンテンツ分析モジュール
Claude APIを使って参考素材や競合バナーの視覚的特徴・構成を分析する。
分析結果はセッションに保存され、修正時のフルコンテキスト再構成に使われる。
"""

import base64
import logging
from typing import Optional

import anthropic

logger = logging.getLogger(__name__)


class ContentAnalyzer:
    """Claude APIを使ったコンテンツ分析"""

    def __init__(self, api_key: str, model: str, max_tokens: int):
        self.client = anthropic.Anthropic(api_key=api_key)
        self.model = model
        self.max_tokens = max_tokens

    def analyze_reference_url(
        self,
        url: str,
        text_content: str = "",
        page_title: str = "",
        image_base64: str = "",
        content_type: str = "html",
        role: str = "reference",
    ) -> str:
        """
        参考素材URLの分析を行う。
        HTMLページの場合はテキストから、画像の場合はビジョン機能で分析する。

        Args:
            role: URLの役割。"product_lp"（商品LP）/ "article_lp"（記事LP）/ "reference"（汎用参考）

        Returns:
            分析結果テキスト
        """
        logger.info("参考素材分析開始: %s (type=%s, role=%s)", url, content_type, role)

        if content_type == "image" and image_base64:
            return self._analyze_image(
                image_base64=image_base64,
                prompt=(
                    "この画像はバナー作成の参考素材です。以下の観点で分析してください:\n"
                    "1. レイアウト構成（要素の配置、バランス）\n"
                    "2. 色使い（メインカラー、アクセントカラー、背景色）\n"
                    "3. テキスト要素（フォントサイズ感、配置、テキストの内容）\n"
                    "4. ビジュアル要素（写真、イラスト、装飾）\n"
                    "5. 全体的な印象とデザインの方向性\n"
                    "6. バナーとして参考になるポイント"
                ),
                context=f"参考素材URL: {url}",
            )
        elif content_type == "html" and text_content:
            # roleに応じてプロンプトを切り替える
            if role == "product_lp":
                prompt = (
                    f"以下は【商品LP（商品紹介ページ）】（{page_title}）のテキスト内容です。\n"
                    "バナー作成に必要な以下の情報を抽出・分析してください:\n"
                    "1. 商品名・ブランド名\n"
                    "2. 主要な特徴・USP（ユニーク・セリング・プロポジション）\n"
                    "3. キャッチフレーズ候補（ページ上の印象的なフレーズ）\n"
                    "4. 価格・割引情報\n"
                    "5. バナーに使えるビジュアルイメージの方向性\n"
                    "6. ターゲット層の示唆"
                )
                context = f"商品LP URL: {url}\nページタイトル: {page_title}"
            elif role == "article_lp":
                prompt = (
                    f"以下は【記事LP（記事形式ランディングページ）】（{page_title}）のテキスト内容です。\n"
                    "バナー作成に必要な以下の情報を抽出・分析してください:\n"
                    "1. 読者が抱える悩み・課題\n"
                    "2. 提案する解決策\n"
                    "3. フックとなる表現・言い回し（クリックを誘う文言）\n"
                    "4. 感情に訴えるキーワード\n"
                    "5. バナーの訴求角度の示唆"
                )
                context = f"記事LP URL: {url}\nページタイトル: {page_title}"
            else:
                # 既存の汎用参考素材分析（後方互換）
                prompt = (
                    f"以下はバナー作成の参考素材として提供されたWebページ（{page_title}）の"
                    "テキスト内容です。以下の観点で分析してください:\n"
                    "1. 商品・サービスの特徴やセールスポイント\n"
                    "2. ターゲット層\n"
                    "3. 訴求のトーン（高級感、親しみやすさ等）\n"
                    "4. バナーに活用できるキーワードや表現\n"
                    "5. デザインの方向性への示唆"
                )
                context = f"参考素材URL: {url}\nページタイトル: {page_title}"

            return self._analyze_text(
                text_content=text_content,
                prompt=prompt,
                context=context,
            )
        else:
            logger.warning("分析可能なコンテンツがありません: %s", url)
            return f"URL: {url} のコンテンツを分析できませんでした。"

    def analyze_product_image(
        self,
        image_base64: str,
        source_info: str = "",
    ) -> str:
        """
        自社商品PNG画像を分析する。
        商品の外観・品質感・推奨背景色などを分析し、
        バナーデザインに活用できる情報を抽出する。

        Args:
            image_base64: 商品画像のbase64エンコードデータ
            source_info: 画像の出典情報（ファイル名等）
        """
        logger.info("商品画像分析開始: %s", source_info)

        return self._analyze_image(
            image_base64=image_base64,
            prompt=(
                "この画像は自社商品の画像です。バナーデザインに活用するため、"
                "以下の観点で詳細に分析してください:\n"
                "1. 商品の外観・形状・サイズ感\n"
                "2. 商品の色・質感・高級感\n"
                "3. 推奨する背景色（商品が映える背景）\n"
                "4. バナー上での商品配置の提案（左・右・中央、大きさの割合）\n"
                "5. 商品から感じられるブランドイメージ・雰囲気\n"
                "6. バナーデザインへの具体的な活用提案"
            ),
            context=f"自社商品画像: {source_info}",
        )

    def analyze_competitor_banner(
        self,
        image_base64: str,
        source_info: str = "",
    ) -> str:
        """
        競合他社バナーを画像分析する。

        Args:
            image_base64: バナー画像のbase64エンコードデータ
            source_info: 画像の出典情報（URL等）
        """
        logger.info("競合バナー分析開始: %s", source_info)

        return self._analyze_image(
            image_base64=image_base64,
            prompt=(
                "この画像は競合他社のバナーです。以下の観点で詳細に分析してください:\n"
                "1. レイアウト構成（要素の配置、情報の優先順位）\n"
                "2. 色使い（配色パターン、ブランドカラーの使い方）\n"
                "3. テキスト要素（キャッチコピー、フォント、サイズ感）\n"
                "4. ビジュアル要素（写真、イラスト、アイコン、装飾）\n"
                "5. CTA（行動喚起）の有無と配置\n"
                "6. 全体的な印象と訴求方法\n"
                "7. 強みと弱み（差別化のヒント）"
            ),
            context=f"競合バナー情報: {source_info}",
        )

    def _analyze_image(
        self,
        image_base64: str,
        prompt: str,
        context: str = "",
    ) -> str:
        """Claude APIのビジョン機能で画像を分析する"""
        # 画像のメディアタイプを推定
        media_type = self._detect_media_type(image_base64)

        messages = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": media_type,
                            "data": image_base64,
                        },
                    },
                    {
                        "type": "text",
                        "text": f"{context}\n\n{prompt}" if context else prompt,
                    },
                ],
            }
        ]

        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                messages=messages,
            )
            result = response.content[0].text
            logger.info("画像分析完了 (%d chars)", len(result))
            return result

        except anthropic.APIError as e:
            error_msg = f"Claude API画像分析エラー: {e}"
            logger.error(error_msg)
            return error_msg

    def _analyze_text(
        self,
        text_content: str,
        prompt: str,
        context: str = "",
    ) -> str:
        """Claude APIでテキストコンテンツを分析する"""
        full_prompt = f"{context}\n\n{prompt}\n\n--- コンテンツ ---\n{text_content}"

        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                messages=[{"role": "user", "content": full_prompt}],
            )
            result = response.content[0].text
            logger.info("テキスト分析完了 (%d chars)", len(result))
            return result

        except anthropic.APIError as e:
            error_msg = f"Claude APIテキスト分析エラー: {e}"
            logger.error(error_msg)
            return error_msg

    def _detect_media_type(self, image_base64: str) -> str:
        """base64データの先頭バイトからメディアタイプを推定する"""
        try:
            header = base64.b64decode(image_base64[:32])
            if header[:8] == b'\x89PNG\r\n\x1a\n':
                return "image/png"
            elif header[:2] == b'\xff\xd8':
                return "image/jpeg"
            elif header[:4] == b'GIF8':
                return "image/gif"
            elif header[:4] == b'RIFF' and header[8:12] == b'WEBP':
                return "image/webp"
        except Exception:
            pass
        # デフォルトはPNG
        return "image/png"
