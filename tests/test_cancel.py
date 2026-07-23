import asyncio
from pathlib import Path

import pytest

from agents.pipeline import BrandGuardianResult
from config import Settings
from extractor import extract_presentation
from harness import SlideHarness
from models import BrandProfile, ReviewResult, SlideBrief
from tests.test_extractor import make_presentation


class SlowFakeClient:
    usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0, "cost_usd": 0.0}
    usage_by_model: dict[str, dict[str, float]] = {}


class SlowFakeAgents:
    def __init__(self) -> None:
        self.client = SlowFakeClient()

    async def curate_brand(self, **_: object) -> BrandProfile:
        return BrandProfile()

    async def create_design_system(self, _: BrandProfile) -> str:
        return ".slide{width:100vw;height:100vh;display:flex;}"

    async def ocr(self, _: Path, **__: object) -> object:
        raise AssertionError("O slide de teste não contém imagem")

    async def create_brief(self, slide: object, ocr: object) -> SlideBrief:
        return SlideBrief(
            slide_number=slide.number,
            title=slide.title,
            narrative="Destaque",
            layout="hero",
            content_blocks=[],
        )

    async def design_slide(self, **_: object) -> str:
        await asyncio.sleep(0.3)
        return "<!doctype html><html><body><main class='slide'><h1>x</h1></main></body></html>"

    async def review_slide(self, *_: object) -> ReviewResult:
        return ReviewResult(approved=True, score=9.5, critique="ok", css_fixes=[])

    async def review_deck(self, _: list[Path]) -> BrandGuardianResult:
        return BrandGuardianResult(approved=True, score=9.5, summary="ok", slides_to_revisit=[])


@pytest.mark.asyncio
async def test_cancel_mid_processing_returns_partial_report(tmp_path: Path) -> None:
    source = tmp_path / "source.pptx"
    make_presentation(source)
    output = tmp_path / "output"
    deck_id = "cancel-test"
    deck = extract_presentation(source, output / deck_id)
    config = Settings(
        output_dir=output,
        upload_dir=output / "uploads",
        max_iterations=1,
        min_score=9,
    )
    harness = SlideHarness(SlowFakeAgents(), config=config)

    task = asyncio.create_task(harness.run(deck_id=deck_id, deck=deck))
    await asyncio.sleep(0.05)
    task.cancel()
    report = await task

    assert report.cancelled is True
    assert task.cancelled() is False
    assert (output / deck_id / "report.json").exists()
