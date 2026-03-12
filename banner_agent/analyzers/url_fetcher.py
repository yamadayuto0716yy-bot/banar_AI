"""
URL取得モジュール
参考素材URLや競合バナーURLからコンテンツを取得する。
WebページのHTMLと画像の両方に対応する。
取得失敗時はエラー情報を返し、呼び出し元がChatworkに通知する。
"""

import base64
import logging
import os
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

# 画像と判定する拡張子
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}

# Content-Typeで画像を判定するパターン
IMAGE_CONTENT_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"}


@dataclass
class FetchResult:
    """URL取得結果"""
    success: bool
    url: str
    # コンテンツタイプ: "html" or "image"
    content_type: str = ""
    # HTMLの場合: テキスト抽出結果
    text_content: str = ""
    # HTMLの場合: ページタイトル
    page_title: str = ""
    # 画像の場合: ローカル保存パス
    image_path: str = ""
    # 画像の場合: base64エンコード済みデータ（分析用）
    image_base64: str = ""
    # エラーの場合: エラーメッセージ
    error_message: str = ""
    # URLの役割: "product_lp" / "article_lp" / "reference" / "competitor" / "image"
    role: str = ""


class UrlFetcher:
    """URLからコンテンツを取得するモジュール"""

    def __init__(self, save_dir: str):
        """
        Args:
            save_dir: ダウンロードした画像の保存先ディレクトリ
        """
        self.save_dir = save_dir
        os.makedirs(save_dir, exist_ok=True)
        self.timeout = 30
        self.headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        }

    def fetch(self, url: str) -> FetchResult:
        """
        URLからコンテンツを取得する。
        URLの拡張子とレスポンスのContent-Typeから
        HTMLか画像かを自動判定する。
        """
        logger.info("URL取得開始: %s", url)

        try:
            # まずHEADリクエストでContent-Typeを確認
            head_response = requests.head(
                url, headers=self.headers, timeout=self.timeout, allow_redirects=True
            )
            content_type_header = head_response.headers.get("Content-Type", "")

            # URL拡張子とContent-Typeから判定
            if self._is_image(url, content_type_header):
                return self._fetch_image(url)
            else:
                return self._fetch_html(url)

        except requests.Timeout:
            error_msg = f"タイムアウト（{self.timeout}秒）: {url}"
            logger.error(error_msg)
            return FetchResult(success=False, url=url, error_message=error_msg)

        except requests.ConnectionError:
            error_msg = f"接続エラー: {url}"
            logger.error(error_msg)
            return FetchResult(success=False, url=url, error_message=error_msg)

        except requests.RequestException as e:
            error_msg = f"取得エラー: {url} - {e}"
            logger.error(error_msg)
            return FetchResult(success=False, url=url, error_message=error_msg)

    def _is_image(self, url: str, content_type: str) -> bool:
        """URLが画像かどうかを判定する"""
        # 拡張子で判定
        parsed = urlparse(url)
        path_lower = parsed.path.lower()
        for ext in IMAGE_EXTENSIONS:
            if path_lower.endswith(ext):
                return True

        # Content-Typeで判定
        for ct in IMAGE_CONTENT_TYPES:
            if ct in content_type.lower():
                return True

        return False

    def _fetch_html(self, url: str) -> FetchResult:
        """WebページのHTMLを取得し、テキストを抽出する"""
        response = requests.get(
            url, headers=self.headers, timeout=self.timeout, allow_redirects=True
        )
        response.raise_for_status()
        response.encoding = response.apparent_encoding or "utf-8"

        soup = BeautifulSoup(response.text, "html.parser")

        # scriptとstyleタグを除去
        for tag in soup(["script", "style", "nav", "footer", "header"]):
            tag.decompose()

        title = soup.title.string.strip() if soup.title and soup.title.string else ""
        text = soup.get_text(separator="\n", strip=True)

        # 過度に長いテキストは先頭を切り出す（Claude APIのトークン制約対策）
        max_chars = 10000
        if len(text) > max_chars:
            text = text[:max_chars] + "\n...(以下省略)"

        logger.info("HTML取得成功: %s (title=%s, %d chars)", url, title, len(text))
        return FetchResult(
            success=True,
            url=url,
            content_type="html",
            text_content=text,
            page_title=title,
        )

    def _fetch_image(self, url: str) -> FetchResult:
        """画像をダウンロードし、ローカルに保存する"""
        response = requests.get(
            url, headers=self.headers, timeout=self.timeout, allow_redirects=True
        )
        response.raise_for_status()

        # ファイル名を生成
        parsed = urlparse(url)
        filename = os.path.basename(parsed.path) or "image.png"
        # ファイル名衝突回避
        save_path = os.path.join(self.save_dir, filename)
        counter = 1
        base, ext = os.path.splitext(save_path)
        while os.path.exists(save_path):
            save_path = f"{base}_{counter}{ext}"
            counter += 1

        with open(save_path, "wb") as f:
            f.write(response.content)

        # base64エンコード（Claude APIへの画像入力用）
        img_base64 = base64.b64encode(response.content).decode("utf-8")

        logger.info("画像ダウンロード成功: %s -> %s", url, save_path)
        return FetchResult(
            success=True,
            url=url,
            content_type="image",
            image_path=save_path,
            image_base64=img_base64,
        )

    def fetch_multiple(self, urls: list[str]) -> list[FetchResult]:
        """複数URLを順次取得する"""
        results = []
        for url in urls:
            result = self.fetch(url)
            results.append(result)
        return results
