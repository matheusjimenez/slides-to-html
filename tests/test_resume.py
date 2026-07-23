import asyncio
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pptx import Presentation
from pptx.util import Inches

import app.main as main_module
from agents.pipeline import BrandGuardianResult
from config import Settings
from extractor import extract_presentation
from harness import SlideHarness
from models import BrandProfile, ProgressEvent, ReviewResult, SlideBrief
from tests.test_extractor import make_presentation

DESIGN_SYSTEM_CSS = """
* { box-sizing: border-box; }
html, body { margin: 0; width: 100%; height: 100%; overflow: hidden; }
.slide {
  width: 100vw; height: 100vh; aspect-ratio: 16/9; overflow: hidden;
  display: flex; padding: 64px; color: #102a43; background: #ffffff;
  font-family: Arial, sans-serif;
}
"""


def make_two_slide_presentation(path: Path) -> None:
    presentation = Presentation()
    for index in range(1, 3):
        slide = presentation.slides.add_slide(presentation.slide_layouts[5])
        slide.shapes.title.text = f"Slide {index}"
        textbox = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(5), Inches(1))
        textbox.text = f"Conteúdo do slide {index}."
    presentation.save(path)


class FakeClient:
    usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0, "cost_usd": 0.0}
    usage_by_model: dict[str, dict[str, float]] = {}


class FakeAgents:
    """Suíte falsa configurável: pode lançar exceção no designer de slides específicos."""

    def __init__(self, failing_slides: set[int] | None = None) -> None:
        self.client = FakeClient()
        self.failing_slides = failing_slides or set()
        self.design_calls: list[int] = []
        self.brand_calls = 0

    async def curate_brand(self, **_: object) -> BrandProfile:
        self.brand_calls += 1
        return BrandProfile()

    async def create_design_system(self, _: BrandProfile) -> str:
        return DESIGN_SYSTEM_CSS

    async def ocr(self, _: Path, **__: object) -> object:
        raise AssertionError("Os slides de teste não contêm imagem")

    async def create_brief(self, slide: object, ocr: object) -> SlideBrief:
        return SlideBrief(
            slide_number=slide.number,
            title=slide.title or f"Slide {slide.number}",
            narrative="Narrativa",
            layout="hero",
            content_blocks=[],
        )

    async def design_slide(self, *, brief: SlideBrief, design_system_css: str, **_: object) -> str:
        self.design_calls.append(brief.slide_number)
        if brief.slide_number in self.failing_slides:
            raise RuntimeError("Falha simulada da API da Anthropic")
        return f"""<!doctype html><html><head><meta charset="utf-8"><style>
        {design_system_css}
        h1 {{ font-size:72px; margin:0; }}
        </style></head><body><main class="slide"><h1>{brief.title}</h1></main></body></html>"""

    async def review_slide(self, _: Path, __: int) -> ReviewResult:
        return ReviewResult(approved=True, score=9.4, critique="Aprovado", css_fixes=[])

    async def review_deck(self, _: list[Path]) -> BrandGuardianResult:
        return BrandGuardianResult(approved=True, score=9.5, summary="ok", slides_to_revisit=[])


def _make_config(output: Path) -> Settings:
    return Settings(
        output_dir=output,
        upload_dir=output / "uploads",
        max_iterations=1,
        min_score=9,
    )


@pytest.mark.asyncio
async def test_resume_skips_completed_slide_and_preserves_score(tmp_path: Path) -> None:
    source = tmp_path / "source.pptx"
    make_presentation(source)
    output = tmp_path / "output"
    deck_id = "resume-deck"
    deck = extract_presentation(source, output / deck_id)
    config = _make_config(output)

    first_agents = FakeAgents()
    first_report = await SlideHarness(first_agents, config=config).run(deck_id=deck_id, deck=deck)
    assert first_report.slides[0].best_score == 9.4
    assert (output / deck_id / "slides" / "01" / "slide-report.json").exists()

    second_agents = FakeAgents()
    events: list[ProgressEvent] = []

    async def collect(event: ProgressEvent) -> None:
        events.append(event)

    resumed = await SlideHarness(second_agents, config=config, progress=collect).run(
        deck_id=deck_id, deck=deck, resume=True
    )

    assert second_agents.design_calls == []
    assert second_agents.brand_calls == 0
    assert resumed.failed_slides == []
    assert resumed.slides[0].recovered is True
    assert resumed.slides[0].best_score == 9.4
    assert resumed.slides[0].content_status == "content"
    assert len(resumed.slides[0].attempts) == 1
    recovered_events = [e for e in events if e.stage == "slide_complete"]
    assert recovered_events and "Recuperado" in recovered_events[0].message


@pytest.mark.asyncio
async def test_slide_failure_keeps_others_and_writes_partial_report(tmp_path: Path) -> None:
    source = tmp_path / "source.pptx"
    make_two_slide_presentation(source)
    output = tmp_path / "output"
    deck_id = "partial-deck"
    deck = extract_presentation(source, output / deck_id)
    config = _make_config(output)

    events: list[ProgressEvent] = []

    async def collect(event: ProgressEvent) -> None:
        events.append(event)

    failing_agents = FakeAgents(failing_slides={1})
    report = await SlideHarness(failing_agents, config=config, progress=collect).run(
        deck_id=deck_id, deck=deck
    )

    assert report.failed_slides == [1]
    assert [slide.slide_number for slide in report.slides] == [2]
    assert (output / deck_id / "report.json").exists()
    assert (output / deck_id / "slides" / "02" / "final.html").exists()
    assert any(e.stage == "slide_error" and e.slide_number == 1 for e in events)
    assert events[-1].stage == "error"
    assert "retomar" in events[-1].message

    # Retomada: apenas o slide que falhou é reprocessado, o outro é recuperado do disco.
    retry_agents = FakeAgents()
    resumed = await SlideHarness(retry_agents, config=config).run(
        deck_id=deck_id, deck=deck, resume=True
    )

    assert retry_agents.design_calls == [1]
    assert resumed.failed_slides == []
    assert [slide.slide_number for slide in resumed.slides] == [1, 2]
    assert resumed.slides[1].recovered is True
    report_data = json.loads((output / deck_id / "report.json").read_text(encoding="utf-8"))
    assert report_data["failed_slides"] == []


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(main_module.settings, "output_dir", tmp_path / "output")
    monkeypatch.setattr(main_module.settings, "upload_dir", tmp_path / "uploads")
    monkeypatch.setattr(main_module, "jobs", {})
    return TestClient(main_module.app)


def test_resume_endpoint_unknown_deck_returns_404(client: TestClient) -> None:
    response = client.post("/api/decks/unknown-deck/resume")
    assert response.status_code == 404


def test_resume_endpoint_running_job_returns_409(client: TestClient, tmp_path: Path) -> None:
    upload_dir = tmp_path / "uploads" / "busy-deck"
    upload_dir.mkdir(parents=True)
    (upload_dir / "source.pptx").write_bytes(b"fake")
    main_module.jobs["busy-deck"] = main_module.Job("busy-deck")

    response = client.post("/api/decks/busy-deck/resume")
    assert response.status_code == 409


def test_resume_endpoint_starts_new_job_with_saved_meta(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload_dir = tmp_path / "uploads" / "retry-deck"
    upload_dir.mkdir(parents=True)
    (upload_dir / "source.pptx").write_bytes(b"fake")
    (upload_dir / "brand-00.png").write_bytes(b"fake")
    (upload_dir / "meta.json").write_text(json.dumps({"brand_mode": "upload"}), encoding="utf-8")

    finished = main_module.Job("retry-deck")
    finished.done = True
    finished.status = "error"
    main_module.jobs["retry-deck"] = finished

    recorded: dict[str, object] = {}

    async def fake_run_job(job, pptx_path, brand_assets, brand_mode, resume=False):
        recorded["brand_assets"] = brand_assets
        recorded["brand_mode"] = brand_mode
        recorded["resume"] = resume
        job.done = True
        job.status = "done"
        await asyncio.sleep(0)

    monkeypatch.setattr(main_module, "_run_job", fake_run_job)

    with client:
        response = client.post("/api/decks/retry-deck/resume")
        assert response.status_code == 202
        body = response.json()
        assert body == {"deck_id": "retry-deck", "events_url": "/api/decks/retry-deck/events"}

        deadline = time.time() + 5
        while not main_module.jobs["retry-deck"].done and time.time() < deadline:
            time.sleep(0.01)

    assert recorded["resume"] is True
    assert recorded["brand_mode"] == "upload"
    assert [path.name for path in recorded["brand_assets"]] == ["brand-00.png"]
    new_job = main_module.jobs["retry-deck"]
    assert new_job is not finished
