from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from agents.client import ClaudeClient
from config import Settings, settings
from models import BrandProfile, ExtractedSlide, ReviewResult, SlideBrief

PROMPTS_DIR = Path(__file__).parent / "prompts"


class OCRResult(BaseModel):
    text: str = ""
    tables: list[list[list[str]]] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)
    uncertain: list[str] = Field(default_factory=list)


class BrandGuardianResult(BaseModel):
    approved: bool
    score: float = Field(ge=0, le=10)
    summary: str
    slides_to_revisit: list[dict[str, Any]] = Field(default_factory=list)


class AgentSuite:
    def __init__(self, client: ClaudeClient, config: Settings = settings) -> None:
        self.client = client
        self.config = config
        # Vazio = sem override; o client herda anthropic_text_model/anthropic_vision_model.
        self._model_overrides: dict[str, str | None] = {
            "brand_curator": config.model_brand_curator or None,
            "design_system": config.model_design_system or None,
            "ocr": config.model_ocr or None,
            "content_strategist": config.model_content_strategist or None,
            "designer": config.model_designer or None,
            "reviewer": config.model_reviewer or None,
            "brand_guardian": config.model_brand_guardian or None,
        }
        self.prompts = {
            path.stem: path.read_text(encoding="utf-8") for path in PROMPTS_DIR.glob("*.md")
        }

    async def curate_brand(
        self,
        *,
        theme: dict[str, Any],
        brand_assets: list[Path],
        mode: str = "merge",
    ) -> BrandProfile:
        prompt = (
            f"Modo: {mode}. Tema extraído:\n"
            f"{json.dumps(theme, ensure_ascii=False, indent=2)}\n"
            f"Assets fornecidos: {[str(path) for path in brand_assets]}"
        )
        result = await self.client.json(
            system=self.prompts["brand_curator"],
            prompt=prompt,
            schema=BrandProfile,
            image_paths=[p for p in brand_assets if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}],
            vision=bool(brand_assets),
            model=self._model_overrides["brand_curator"],
            agent="brand_curator",
            phase="brand",
        )
        assert isinstance(result, BrandProfile)
        return result

    async def create_design_system(self, brand: BrandProfile) -> str:
        css = await self.client.text(
            system=self.prompts["design_system"],
            prompt=json.dumps(brand.model_dump(), ensure_ascii=False, indent=2),
            model=self._model_overrides["design_system"],
            agent="design_system",
            phase="design_system",
        )
        return re.sub(r"^```(?:css)?\s*|\s*```$", "", css.strip(), flags=re.MULTILINE)

    async def ocr(self, image_path: Path, *, slide_number: int | None = None) -> OCRResult:
        result = await self.client.json(
            system=self.prompts["ocr"],
            prompt="Transcreva a imagem anexada.",
            schema=OCRResult,
            image_paths=[image_path],
            vision=True,
            model=self._model_overrides["ocr"],
            agent="ocr",
            phase="ocr",
            slide_number=slide_number,
        )
        assert isinstance(result, OCRResult)
        return result

    async def create_brief(self, slide: ExtractedSlide, ocr: dict[str, OCRResult]) -> SlideBrief:
        payload = {"slide": slide.model_dump(), "ocr_by_asset": {k: v.model_dump() for k, v in ocr.items()}}
        result = await self.client.json(
            system=self.prompts["content_strategist"],
            prompt=json.dumps(payload, ensure_ascii=False, indent=2),
            schema=SlideBrief,
            model=self._model_overrides["content_strategist"],
            agent="content_strategist",
            phase="strategy",
            slide_number=slide.number,
        )
        assert isinstance(result, SlideBrief)
        return result

    async def design_slide(
        self,
        *,
        brief: SlideBrief,
        design_system_css: str,
        previous_html: str | None = None,
        fixes: list[str] | None = None,
    ) -> str:
        prompt = (
            "DESIGN SYSTEM:\n"
            f"<style>\n{design_system_css}\n</style>\n\n"
            f"BRIEFING:\n{json.dumps(brief.model_dump(), ensure_ascii=False, indent=2)}"
        )
        if previous_html and fixes:
            prompt += (
                "\n\nHTML ANTERIOR:\n"
                + previous_html
                + "\n\nCORREÇÕES OBRIGATÓRIAS:\n"
                + json.dumps(fixes, ensure_ascii=False, indent=2)
            )
        html = await self.client.text(
            system=self.prompts["designer"],
            prompt=prompt,
            model=self._model_overrides["designer"],
            agent="designer",
            phase="wave1",
            slide_number=brief.slide_number,
            thinking=True,
        )
        return re.sub(r"^```(?:html)?\s*|\s*```$", "", html.strip(), flags=re.MULTILINE)

    async def edit_slide(
        self,
        *,
        html: str,
        design_system_css: str,
        instruction: str,
        slide_number: int,
    ) -> str:
        prompt = (
            "DESIGN SYSTEM:\n"
            f"<style>\n{design_system_css}\n</style>\n\n"
            "HTML ATUAL DO SLIDE:\n"
            f"{html}\n\n"
            "INSTRUÇÃO DO USUÁRIO (aplique apenas isto, preservando o restante):\n"
            f"{instruction}"
        )
        result = await self.client.text(
            system=self.prompts["editor"],
            prompt=prompt,
            model=self._model_overrides["designer"],
            agent="editor",
            phase="manual_edit",
            slide_number=slide_number,
            thinking=True,
        )
        return re.sub(r"^```(?:html)?\s*|\s*```$", "", result.strip(), flags=re.MULTILINE)

    async def review_slide(self, screenshot: Path, slide_number: int) -> ReviewResult:
        result = await self.client.json(
            system=self.prompts["reviewer"],
            prompt=f"Avalie o slide {slide_number}.",
            schema=ReviewResult,
            image_paths=[screenshot],
            vision=True,
            model=self._model_overrides["reviewer"],
            agent="reviewer",
            phase="wave3",
            slide_number=slide_number,
            thinking=self.config.enable_thinking_reviewer,
        )
        assert isinstance(result, ReviewResult)
        return result

    async def review_deck(self, screenshots: list[Path]) -> BrandGuardianResult:
        result = await self.client.json(
            system=self.prompts["brand_guardian"],
            prompt=f"Analise os {len(screenshots)} slides anexados, na ordem.",
            schema=BrandGuardianResult,
            image_paths=screenshots,
            vision=True,
            model=self._model_overrides["brand_guardian"],
            agent="brand_guardian",
            phase="guardian",
        )
        assert isinstance(result, BrandGuardianResult)
        return result
