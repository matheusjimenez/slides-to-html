from harness.orchestrator import SlideHarness
from models import ExtractedSlide, SlideElement


def _box() -> dict[str, float]:
    return {"x": 0, "y": 0, "width": 100, "height": 100}


def _slide(elements: list[SlideElement], notes: str | None = None) -> ExtractedSlide:
    return ExtractedSlide(number=1, title=None, notes=notes, elements=elements)


def test_slide_without_text_table_or_notes_is_empty() -> None:
    slide = _slide([SlideElement(kind="shape", metadata={"fill": "#FFFFFF"}, **_box())])
    assert SlideHarness._slide_has_content(slide, {}) is False


def test_slide_with_text_has_content() -> None:
    slide = _slide([SlideElement(kind="text", text="Hipertensão em números", **_box())])
    assert SlideHarness._slide_has_content(slide, {}) is True


def test_slide_with_table_content_has_content() -> None:
    element = SlideElement(kind="table", table=[["Grupo", "Taxa"], ["Adultos", "32%"]], **_box())
    slide = _slide([element])
    assert SlideHarness._slide_has_content(slide, {}) is True


def test_slide_with_notes_has_content() -> None:
    slide = _slide([], notes="Falar sobre epidemiologia")
    assert SlideHarness._slide_has_content(slide, {}) is True


def test_empty_slide_html_is_deterministic() -> None:
    slide = _slide([])
    css = ".slide { display:flex; }"
    first = SlideHarness._render_empty_slide_html(slide, css)
    second = SlideHarness._render_empty_slide_html(slide, css)
    assert first == second
    assert "01" in first
