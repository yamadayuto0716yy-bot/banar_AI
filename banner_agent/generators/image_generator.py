"""
画像生成モジュール
Google Gemini APIを使ってバナー画像を生成する。
"""

import base64
import logging
import os
from typing import Optional

from google import genai
from google.genai import types
from PIL import Image

logger = logging.getLogger(__name__)


class ImageGenerator:
    """Gemini APIを使った画像生成"""

    def __init__(self, api_key: str, model: str):
        self.client = genai.Client(api_key=api_key)
        self.model = model
        # リトライ回数（Gemini API失敗時）
        self.max_retries = 2

    def generate(
        self,
        prompt: str,
        save_path: str,
        width: int = 1080,
        height: int = 1080,
    ) -> Optional[str]:
        """
        プロンプトからバナー画像を生成し、PNGで保存する。

        Args:
            prompt: 画像生成プロンプト（英語）
            save_path: 保存先ファイルパス
            width: 画像幅（px）
            height: 画像高さ（px）

        Returns:
            成功時は保存先パス、失敗時はNone
        """
        logger.info("画像生成開始: %s", save_path)

        # 保存先ディレクトリを作成
        os.makedirs(os.path.dirname(save_path), exist_ok=True)

        # サイズ指示をプロンプトに追加
        full_prompt = (
            f"{prompt}\n\n"
            f"Image specifications: {width}x{height} pixels, "
            "high quality, professional banner design."
        )

        for attempt in range(1, self.max_retries + 1):
            try:
                response = self.client.models.generate_content(
                    model=self.model,
                    contents=full_prompt,
                    config=types.GenerateContentConfig(
                        response_modalities=["IMAGE", "TEXT"],
                    ),
                )

                image_data = None
                candidate = response.candidates[0] if response.candidates else None
                parts = candidate.content.parts if (candidate and candidate.content) else []
                for part in parts:
                    if part.inline_data is not None:
                        image_data = part.inline_data.data
                        break

                if image_data:
                    with open(save_path, "wb") as f:
                        f.write(image_data)

                    # 1080x1080にリサイズ（生成画像がサイズ指定通りでない場合）
                    self._ensure_size(save_path, width, height)

                    logger.info("画像生成成功: %s (attempt %d)", save_path, attempt)
                    return save_path
                else:
                    logger.warning(
                        "画像生成レスポンスが空 (attempt %d/%d)",
                        attempt, self.max_retries
                    )

            except Exception as e:
                logger.warning(
                    "画像生成失敗 (attempt %d/%d): %s",
                    attempt, self.max_retries, e
                )
                if attempt == self.max_retries:
                    logger.error("画像生成が全リトライ失敗: %s", e)
                    return None

        return None

    def generate_multiple(
        self,
        prompts: list[str],
        save_dir: str,
        prefix: str = "proposal",
        width: int = 1080,
        height: int = 1080,
    ) -> list[Optional[str]]:
        """
        複数プロンプトから画像を順次生成する。

        Returns:
            保存先パスのリスト（失敗時はNone）
        """
        results = []
        os.makedirs(save_dir, exist_ok=True)

        for i, prompt in enumerate(prompts, 1):
            save_path = os.path.join(save_dir, f"{prefix}_{i}.png")
            result = self.generate(prompt, save_path, width, height)
            results.append(result)

        return results

    def _ensure_size(self, image_path: str, width: int, height: int) -> None:
        """画像を指定サイズにリサイズする（サイズが異なる場合のみ）"""
        try:
            with Image.open(image_path) as img:
                if img.size != (width, height):
                    logger.info(
                        "画像リサイズ: %s -> %dx%d",
                        img.size, width, height
                    )
                    resized = img.resize((width, height), Image.LANCZOS)
                    resized.save(image_path, "PNG")
        except Exception as e:
            logger.warning("画像リサイズ失敗（元画像をそのまま使用）: %s", e)
