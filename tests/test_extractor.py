from pathlib import Path

from pptx import Presentation
from pptx.enum.dml import MSO_FILL
from pptx.util import Inches

from extractor import extract_presentation
from extractor.pptx import _solid_fill_color


def make_presentation(path: Path) -> None:
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    title = slide.shapes.title
    title.text = "Hipertensão em números"
    textbox = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(5), Inches(1))
    textbox.text = "32% dos adultos convivem com hipertensão."
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(3.5), Inches(5), Inches(1.5)).table
    table.cell(0, 0).text = "Grupo"
    table.cell(0, 1).text = "Taxa"
    table.cell(1, 0).text = "Adultos"
    table.cell(1, 1).text = "32%"
    presentation.save(path)


def test_extracts_text_table_and_theme(tmp_path: Path) -> None:
    pptx_path = tmp_path / "sample.pptx"
    make_presentation(pptx_path)
    deck = extract_presentation(pptx_path, tmp_path / "result")

    assert len(deck.slides) == 1
    assert deck.slides[0].title == "Hipertensão em números"
    assert any(element.text and "32%" in element.text for element in deck.slides[0].elements)
    assert any(element.table and element.table[1][1] == "32%" for element in deck.slides[0].elements)
    assert (tmp_path / "result" / "content.json").exists()
    assert "colors" in deck.theme


def test_solid_fill_color_skips_blip_fill() -> None:
    class PictureFill:
        type = MSO_FILL.PICTURE

        @property
        def fore_color(self):
            raise TypeError(
                "fill type _BlipFill has no foreground color, call .solid() or .patterned() first"
            )

    class Shape:
        fill = PictureFill()

    assert _solid_fill_color(Shape()) is None
