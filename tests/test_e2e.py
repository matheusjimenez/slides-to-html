from pathlib import Path

import pytest

from agents.pipeline import BrandGuardianResult
from config import Settings
from extractor import extract_presentation
from harness import SlideHarness
from models import BrandProfile, ReviewResult, SlideBrief
from tests.test_extractor import make_presentation


class FakeClient:
    usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0, "cost_usd": 0.0}
    usage_by_model: dict[str, dict[str, float]] = {}


class FakeAgents:
    def __init__(self) -> None:
        self.client = FakeClient()
        self.review_calls = 0

    async def curate_brand(self, **_: object) -> BrandProfile:
        return BrandProfile()

    async def create_design_system(self, _: BrandProfile) -> str:
        return """
        * { box-sizing: border-box; }
        html, body { margin: 0; width: 100%; height: 100%; overflow: hidden; }
        .slide {
          width: 100vw; height: 100vh; aspect-ratio: 16/9; overflow: hidden;
          display: flex; padding: 64px; color: #102a43; background: #ffffff;
          font-family: Arial, sans-serif;
        }
        """

    async def ocr(self, _: Path, **__: object) -> object:
        raise AssertionError("O slide de teste não contém imagem")

    async def create_brief(self, slide: object, ocr: object) -> SlideBrief:
        return SlideBrief(
            slide_number=slide.number,
            title=slide.title,
            narrative="Destaque da prevalência",
            layout="hero",
            content_blocks=[{"type": "metric", "value": "32%", "label": "dos adultos"}],
        )

    async def design_slide(self, *, brief: SlideBrief, design_system_css: str, **_: object) -> str:
        return f"""<!doctype html><html><head><meta charset="utf-8"><style>
        {design_system_css}
        .content {{ display:flex; flex-direction:column; justify-content:center; gap:24px; }}
        h1 {{ font-size:72px; margin:0; }} p {{ font-size:32px; margin:0; }}
        </style></head><body><main class="slide"><section class="content">
        <h1>{brief.title}</h1><p>32% dos adultos</p>
        </section></main></body></html>"""

    async def review_slide(self, _: Path, __: int) -> ReviewResult:
        self.review_calls += 1
        return ReviewResult(approved=True, score=9.4, critique="Aprovado", css_fixes=[])

    async def review_deck(self, _: list[Path]) -> BrandGuardianResult:
        return BrandGuardianResult(
            approved=True,
            score=9.5,
            summary="Deck consistente",
            slides_to_revisit=[],
        )


@pytest.mark.asyncio
async def test_complete_three_wave_pipeline(tmp_path: Path) -> None:
    source = tmp_path / "source.pptx"
    make_presentation(source)
    output = tmp_path / "output"
    deck_id = "test-deck"
    deck = extract_presentation(source, output / deck_id)
    config = Settings(
        output_dir=output,
        upload_dir=output / "uploads",
        max_iterations=3,
        min_score=9,
    )
    agents = FakeAgents()

    report = await SlideHarness(agents, config=config).run(deck_id=deck_id, deck=deck)

    assert report.slides[0].approved is True
    assert report.slides[0].best_score == 9.4
    assert agents.review_calls == 1
    assert (output / deck_id / "slides" / "01" / "final.png").exists()
    assert (output / deck_id / "index.html").exists()
    assert (output / deck_id / "report.json").exists()
