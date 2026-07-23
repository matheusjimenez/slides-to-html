import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from models import DeckReport, SlideReport

EDITED_HTML = (
    "<!doctype html><html><head><meta charset='utf-8'></head>"
    "<body><main class='slide'><h1>Editado manualmente</h1></main></body></html>"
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
        deck_id="manual-deck",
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
    return TestClient(main_module.app)


def test_manual_save_persists_html_and_updates_report(client: TestClient, tmp_path: Path) -> None:
    deck_dir = tmp_path / "manual-deck"
    _write_deck_fixture(deck_dir)

    response = client.post(
        "/api/decks/manual-deck/slides/1/manual-save",
        json={"html": EDITED_HTML},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["slide_number"] == 1
    assert body["screenshot_url"] == "/output/manual-deck/slides/01/final.png"
    assert body["instruction"] == "Edição manual"

    slide_dir = deck_dir / "slides" / "01"
    final_html = (slide_dir / "final.html").read_text(encoding="utf-8")
    assert "Editado manualmente" in final_html
    assert (slide_dir / "final.png").exists()
    assert (slide_dir / "edit-1.html").read_text(encoding="utf-8") == EDITED_HTML
    assert (slide_dir / "edit-1.png").exists()

    report = json.loads((deck_dir / "report.json").read_text(encoding="utf-8"))
    edits = report["slides"][0]["edits"]
    assert len(edits) == 1
    assert edits[0]["instruction"] == "Edição manual"


def test_manual_save_rejects_empty_html(client: TestClient, tmp_path: Path) -> None:
    deck_dir = tmp_path / "manual-deck"
    _write_deck_fixture(deck_dir)

    for payload in ("", "   \n\t "):
        response = client.post(
            "/api/decks/manual-deck/slides/1/manual-save",
            json={"html": payload},
        )
        assert response.status_code == 422


def test_manual_save_missing_deck_returns_404(client: TestClient) -> None:
    response = client.post(
        "/api/decks/unknown-deck/slides/1/manual-save",
        json={"html": EDITED_HTML},
    )
    assert response.status_code == 404


def test_manual_save_missing_slide_returns_404(client: TestClient, tmp_path: Path) -> None:
    deck_dir = tmp_path / "manual-deck"
    _write_deck_fixture(deck_dir)

    response = client.post(
        "/api/decks/manual-deck/slides/99/manual-save",
        json={"html": EDITED_HTML},
    )
    assert response.status_code == 404


def test_editor_page_serves_editor_html(client: TestClient) -> None:
    response = client.get("/editor/qualquer-deck/3")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    editor_html = (main_module.STATIC_DIR / "editor.html").read_text(encoding="utf-8")
    assert response.text == editor_html


def test_editor_static_assets_are_served(client: TestClient) -> None:
    js_response = client.get("/static/editor.js")
    assert js_response.status_code == 200

    css_response = client.get("/static/editor.css")
    assert css_response.status_code == 200
