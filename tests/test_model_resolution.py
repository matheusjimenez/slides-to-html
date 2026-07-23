from pathlib import Path
from typing import Any

import pytest

from agents.pipeline import AgentSuite, BrandGuardianResult, OCRResult
from config import Settings
from models import BrandProfile, ExtractedSlide, ReviewResult, SlideBrief


class RecordingClient:
    """ClaudeClient fake que registra os kwargs de cada chamada sem tocar a API real."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def json(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        schema = kwargs.get("schema")
        if schema is OCRResult:
            return OCRResult(text="32%")
        if schema is SlideBrief:
            return SlideBrief(
                slide_number=1, title="Título", narrative="Narrativa", layout="hero", content_blocks=[]
            )
        if schema is ReviewResult:
            return ReviewResult(approved=True, score=9.5, critique="Aprovado")
        if schema is BrandGuardianResult:
            return BrandGuardianResult(approved=True, score=9.5, summary="Consistente")
        if schema is BrandProfile:
            return BrandProfile()
        raise AssertionError(f"schema inesperado: {schema}")

    async def text(self, **kwargs: Any) -> str:
        self.calls.append(kwargs)
        return "<html></html>"


def make_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "model_brand_curator": "",
        "model_design_system": "",
        "model_ocr": "claude-haiku-4-5",
        "model_content_strategist": "claude-haiku-4-5",
        "model_designer": "",
        "model_reviewer": "",
        "model_brand_guardian": "",
        "enable_thinking_reviewer": False,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


def make_suite(config: Settings) -> tuple[AgentSuite, RecordingClient]:
    client = RecordingClient()
    return AgentSuite(client, config=config), client  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_override_reaches_client_for_economy_agents(tmp_path: Path) -> None:
    suite, client = make_suite(make_settings())

    await suite.ocr(tmp_path / "img.png", slide_number=1)
    slide = ExtractedSlide(number=1, title="Título")
    await suite.create_brief(slide, {})

    ocr_call, brief_call = client.calls
    assert ocr_call["agent"] == "ocr"
    assert ocr_call["model"] == "claude-haiku-4-5"
    assert brief_call["agent"] == "content_strategist"
    assert brief_call["model"] == "claude-haiku-4-5"


@pytest.mark.asyncio
async def test_agents_without_override_pass_model_none(tmp_path: Path) -> None:
    suite, client = make_suite(make_settings())

    await suite.curate_brand(theme={}, brand_assets=[])
    await suite.create_design_system(BrandProfile())
    brief = SlideBrief(
        slide_number=1, title="Título", narrative="Narrativa", layout="hero", content_blocks=[]
    )
    await suite.design_slide(brief=brief, design_system_css="")
    await suite.review_slide(tmp_path / "shot.png", 1)
    await suite.review_deck([tmp_path / "shot.png"])
    await suite.edit_slide(html="<html></html>", design_system_css="", instruction="ajuste", slide_number=1)

    by_agent = {call["agent"]: call for call in client.calls}
    for agent in ("brand_curator", "design_system", "designer", "reviewer", "brand_guardian", "editor"):
        assert by_agent[agent]["model"] is None, agent


@pytest.mark.asyncio
async def test_explicit_override_wins_for_strong_tier_agent(tmp_path: Path) -> None:
    suite, client = make_suite(make_settings(model_reviewer="claude-opus-4-5"))

    await suite.review_slide(tmp_path / "shot.png", 1)

    assert client.calls[0]["model"] == "claude-opus-4-5"


@pytest.mark.asyncio
async def test_reviewer_thinking_follows_dedicated_flag(tmp_path: Path) -> None:
    suite, client = make_suite(make_settings())
    await suite.review_slide(tmp_path / "shot.png", 1)
    assert client.calls[0]["thinking"] is False

    suite, client = make_suite(make_settings(enable_thinking_reviewer=True))
    await suite.review_slide(tmp_path / "shot.png", 1)
    assert client.calls[0]["thinking"] is True
