"""
プロンプト構築モジュール
Claude APIを使って、Gemini画像生成用のプロンプトを構築する。
初回は3案分のプロンプト、修正時はフルコンテキストから修正版プロンプトを生成する。
"""

import json
import logging

import anthropic

logger = logging.getLogger(__name__)


class PromptBuilder:
    """Gemini画像生成用プロンプトの構築"""

    def __init__(self, api_key: str, model: str, max_tokens: int):
        self.client = anthropic.Anthropic(api_key=api_key)
        self.model = model
        self.max_tokens = max_tokens

    def build_initial_prompts(
        self,
        instruction: str,
        product_data: str,
        banner_text: str,
        reference_analysis: str,
        competitor_analysis: str,
        banner_width: int,
        banner_height: int,
        proposal_count: int = 3,
        target_audience: str = "",
        appeal_points: str = "",
        colors_atmosphere: str = "",
        product_lp_url: str = "",
        article_lp_url: str = "",
    ) -> list[dict]:
        """
        初回3案分の画像生成プロンプトを構築する。

        Args:
            target_audience: ターゲット層（ヒアリング情報）
            appeal_points: 訴求ポイント・キャンペーン目的（ヒアリング情報）
            colors_atmosphere: 使用カラー・NGカラー・雰囲気（ヒアリング情報）
            product_lp_url: 商品LPのURL（ラベル付き入力）
            article_lp_url: 記事LPのURL（ラベル付き入力）

        Returns:
            [{"prompt": "...", "design_intent": "..."}, ...] のリスト
        """
        logger.info("初回プロンプト構築開始 (%d案)", proposal_count)

        # カラー・雰囲気指定があれば厳守ルールをsystem_promptに追加
        color_rule = ""
        if colors_atmosphere:
            color_rule = (
                f"\n- カラー・雰囲気の指定（『{colors_atmosphere}』）は必ず厳守してください。"
                "NGカラーがある場合は絶対に使用しないでください。"
            )

        system_prompt = (
            "あなたはプロのバナーデザインディレクターです。\n"
            "与えられた情報をもとに、画像生成AI（Gemini）に渡すための"
            "バナー画像生成プロンプトを作成してください。\n\n"
            "重要なルール:\n"
            "- バナー上に表示するテキスト（キャッチコピー等）はユーザーが指定したものを"
            "そのまま使ってください。AIが文言を変更・改善してはいけません。\n"
            "- 各案は異なるデザインアプローチにしてください（レイアウト、色調、雰囲気を変える）\n"
            f"- バナーサイズは {banner_width}x{banner_height}px です\n"
            "- プロンプトは英語で記述してください（Geminiの画像生成品質向上のため）\n"
            "- 日本語テキストをバナーに含める場合は、プロンプト内で明示的に指定してください"
            f"{color_rule}"
        )

        # ヒアリング情報セクションを動的に組み立て
        hearing_sections = ""
        if target_audience:
            hearing_sections += f"\n\n【ターゲット層】\n{target_audience}"
        if appeal_points:
            hearing_sections += f"\n\n【訴求ポイント・キャンペーン目的】\n{appeal_points}"
        if colors_atmosphere:
            hearing_sections += f"\n\n【使用カラー・NGカラー・雰囲気】\n{colors_atmosphere}"
        if product_lp_url:
            hearing_sections += f"\n\n【商品LP URL】\n{product_lp_url}"
        if article_lp_url:
            hearing_sections += f"\n\n【記事LP URL】\n{article_lp_url}"

        user_prompt = (
            f"以下の情報をもとに、{proposal_count}案の異なるバナーデザインプロンプトを"
            "作成してください。\n\n"
            f"【依頼内容】\n{instruction}\n\n"
            f"【商材データ】\n{product_data}\n\n"
            f"【バナー上のテキスト（変更不可）】\n{banner_text}"
            f"{hearing_sections}\n\n"
            f"【参考素材・商品LPの分析結果】\n{reference_analysis}\n\n"
            f"【競合バナーの分析結果】\n{competitor_analysis}\n\n"
            "以下のJSON形式で回答してください。JSONのみを出力し、他のテキストは不要です:\n"
            "```json\n"
            "[\n"
            '  {"prompt": "英語の画像生成プロンプト", "design_intent": "この案の設計意図（日本語）"},\n'
            "  ...\n"
            "]\n"
            "```"
        )

        return self._call_claude_for_prompts(system_prompt, user_prompt, proposal_count)

    def build_revision_prompt(self, full_context: str) -> dict:
        """
        修正時のプロンプトを構築する。
        full_contextはcontext_builder.pyが統合したフルコンテキスト。

        Returns:
            {"prompt": "...", "design_intent": "...",
             "maintained_elements": "...", "changed_elements": "..."}
        """
        logger.info("修正プロンプト構築開始")

        system_prompt = (
            "あなたはプロのバナーデザインディレクターです。\n"
            "これまでの経緯と最新の修正指示をもとに、修正版バナーの"
            "画像生成プロンプトを作成してください。\n\n"
            "重要なルール:\n"
            "- バナー上のテキスト（キャッチコピー等）はユーザーが指定したものを"
            "そのまま使ってください\n"
            "- 修正指示で言及されていない要素は、前回の良い点を維持してください\n"
            "- 修正指示に従いつつ、全体の統一感を保ってください\n"
            "- プロンプトは英語で記述してください\n"
            "- 維持する要素と変更する要素を明確にしてください"
        )

        user_prompt = (
            "以下のフルコンテキストをもとに、修正版バナーの画像生成プロンプトを"
            "1案作成してください。\n\n"
            f"{full_context}\n\n"
            "以下のJSON形式で回答してください。JSONのみを出力し、他のテキストは不要です:\n"
            "```json\n"
            "{\n"
            '  "prompt": "英語の画像生成プロンプト",\n'
            '  "design_intent": "この修正の設計意図（日本語）",\n'
            '  "maintained_elements": "維持した要素（日本語）",\n'
            '  "changed_elements": "変更した要素（日本語）"\n'
            "}\n"
            "```"
        )

        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
            )
            result_text = response.content[0].text
            parsed = self._parse_json_response(result_text)

            if isinstance(parsed, dict) and "prompt" in parsed:
                logger.info("修正プロンプト構築完了")
                return parsed
            else:
                logger.error("修正プロンプトのパース失敗: %s", result_text[:200])
                return {
                    "prompt": result_text,
                    "design_intent": "パース失敗のためraw出力",
                    "maintained_elements": "",
                    "changed_elements": "",
                }

        except anthropic.APIError as e:
            logger.error("Claude API修正プロンプトエラー: %s", e)
            raise

    def _call_claude_for_prompts(
        self, system_prompt: str, user_prompt: str, expected_count: int
    ) -> list[dict]:
        """Claude APIを呼び出してプロンプトリストを取得する"""
        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
            )
            result_text = response.content[0].text
            parsed = self._parse_json_response(result_text)

            if isinstance(parsed, list) and len(parsed) >= expected_count:
                logger.info("初回プロンプト構築完了 (%d案)", len(parsed))
                return parsed[:expected_count]
            else:
                logger.error("プロンプトリストのパース失敗: %s", result_text[:200])
                return [
                    {"prompt": result_text, "design_intent": "パース失敗のためraw出力"}
                ]

        except anthropic.APIError as e:
            logger.error("Claude API初回プロンプトエラー: %s", e)
            raise

    def _parse_json_response(self, text: str):
        """Claude APIの応答からJSONをパースする"""
        # ```json ... ``` ブロックを探す
        if "```json" in text:
            start = text.index("```json") + len("```json")
            end = text.index("```", start)
            json_str = text[start:end].strip()
        elif "```" in text:
            start = text.index("```") + len("```")
            end = text.index("```", start)
            json_str = text[start:end].strip()
        else:
            json_str = text.strip()

        return json.loads(json_str)
