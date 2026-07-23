import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from models import DeckReport, SlideReport


class FakeEditAgents:
    async def edit_slide(self, **_: object) -> str:
        return (
            "<!doctype html><html><head><meta charset='utf-8'></head>"
            "<body><main class='slide'><h1>Editado</h1></main></body></html>"
        )


def _write_deck_fixture(deck_dir: Path) -> None:
    slide_dir = deck_dir / "slides" / "01"
    slide_dir.mkdir(parents=True, exist_ok=True)
    (slide_dir / "final.html").write_text(
        "<!doctype html><html><body><main class='slide'><h1>Original</h1></main></body></html>",
        encoding="utf-8",
    )
    (deck_dir / "design-system.css").write_text(".slide{display:flex;}", encoding="utf-8")

    report = DeckReport(
        deck_id="edit-deck",
        source="source.pptx",
        design_system_path=str(deck_dir / "design-system.css"),
        slides=[
            SlideReport(
                slide_number=1,
                approved=True,
                best_score=9.2,
                best_html_path=str(slide_dir / "final.html"),
                best_screenshot_path=str(slide_dir / "final.png"),
                attempts=[],
            )
        ],
        final_deck_path=str(deck_dir / "index.html"),
    )
    (deck_dir / "report.json").write_text(
        json.dumps(report.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8"
    )


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(main_module.settings, "output_dir", tmp_path)
    monkeypatch.setattr(main_module, "_edit_agents", FakeEditAgents())
    monkeypatch.setattr(main_module, "_get_edit_agents", lambda: FakeEditAgents())
    return TestClient(main_module.app)


def test_edit_slide_applies_instruction_and_updates_report(
    client: TestClient, tmp_path: Path
) -> None:
    deck_dir = tmp_path / "edit-deck"
    _write_deck_fixture(deck_dir)

    response = client.post(
        "/api/decks/edit-deck/slides/1/edit",
        json={"instruction": "Aumente o título"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["slide_number"] == 1
    assert body["screenshot_url"] == "/output/edit-deck/slides/01/final.png"
    assert "instruction" in body

    final_html = (deck_dir / "slides" / "01" / "final.html").read_text(encoding="utf-8")
    assert "Editado" in final_html
    assert (deck_dir / "slides" / "01" / "final.png").exists()

    report = json.loads((deck_dir / "report.json").read_text(encoding="utf-8"))
    assert len(report["slides"][0]["edits"]) == 1
    assert report["slides"][0]["edits"][0]["instruction"] == "Aumente o título"


def test_edit_slide_rejects_empty_instruction(client: TestClient, tmp_path: Path) -> None:
    deck_dir = tmp_path / "edit-deck"
    _write_deck_fixture(deck_dir)

    response = client.post("/api/decks/edit-deck/slides/1/edit", json={"instruction": "   "})
    assert response.status_code == 422


def test_edit_slide_missing_deck_returns_404(client: TestClient) -> None:
    response = client.post(
        "/api/decks/unknown-deck/slides/1/edit",
        json={"instruction": "qualquer coisa"},
    )
    assert response.status_code == 404
