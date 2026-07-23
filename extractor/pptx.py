from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from pptx import Presentation
from pptx.enum.dml import MSO_FILL
from pptx.enum.shapes import MSO_SHAPE_TYPE

from models import ExtractedDeck, ExtractedSlide, SlideElement, TextRun

EMU_PER_INCH = 914400
PPTX_NS = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}


def _inches(value: int) -> float:
    return round(value / EMU_PER_INCH, 4)


def _rgb(color_format: object) -> str | None:
    try:
        rgb = getattr(color_format, "rgb", None)
        return f"#{rgb}" if rgb else None
    except (AttributeError, TypeError, ValueError):
        return None


def _solid_fill_color(shape: object) -> str | None:
    try:
        fill = shape.fill
    except (AttributeError, TypeError, ValueError):
        return None
    try:
        if fill.type != MSO_FILL.SOLID:
            return None
        return _rgb(fill.fore_color)
    except (AttributeError, TypeError, ValueError):
        return None


def _extract_runs(shape: object) -> tuple[str, list[TextRun]]:
    text_frame = getattr(shape, "text_frame", None)
    if text_frame is None:
        return "", []

    paragraphs: list[str] = []
    runs: list[TextRun] = []
    for paragraph in text_frame.paragraphs:
        paragraphs.append(paragraph.text)
        for run in paragraph.runs:
            font = run.font
            runs.append(
                TextRun(
                    text=run.text,
                    bold=font.bold,
                    italic=font.italic,
                    font_size_pt=font.size.pt if font.size else None,
                    font_name=font.name,
                    color=_rgb(font.color),
                )
            )
    return "\n".join(paragraphs).strip(), runs


def _shape_box(shape: object) -> dict[str, float]:
    return {
        "x": _inches(shape.left),
        "y": _inches(shape.top),
        "width": _inches(shape.width),
        "height": _inches(shape.height),
    }


def _extract_shape(shape: object, assets_dir: Path, slide_number: int, index: int) -> SlideElement | None:
    box = _shape_box(shape)

    if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
        image = shape.image
        extension = image.ext or "png"
        asset = assets_dir / f"slide-{slide_number:02d}-image-{index:02d}.{extension}"
        asset.write_bytes(image.blob)
        return SlideElement(
            kind="image",
            asset_path=str(asset),
            metadata={
                "content_type": image.content_type,
                "crop": {
                    "left": shape.crop_left,
                    "right": shape.crop_right,
                    "top": shape.crop_top,
                    "bottom": shape.crop_bottom,
                },
            },
            **box,
        )

    if getattr(shape, "has_table", False):
        table = [[cell.text.strip() for cell in row.cells] for row in shape.table.rows]
        return SlideElement(kind="table", table=table, **box)

    if getattr(shape, "has_text_frame", False):
        text, runs = _extract_runs(shape)
        if text:
            placeholder_type = None
            if getattr(shape, "is_placeholder", False):
                placeholder_type = str(shape.placeholder_format.type)
            return SlideElement(
                kind="text",
                text=text,
                runs=runs,
                metadata={"placeholder_type": placeholder_type},
                **box,
            )

    if shape.shape_type in {MSO_SHAPE_TYPE.AUTO_SHAPE, MSO_SHAPE_TYPE.FREEFORM}:
        fill_type = None
        try:
            fill_type = str(shape.fill.type) if shape.fill.type is not None else None
        except (AttributeError, TypeError, ValueError):
            pass
        return SlideElement(
            kind="shape",
            metadata={
                "shape_type": str(getattr(shape, "auto_shape_type", shape.shape_type)),
                "fill": _solid_fill_color(shape),
                "fill_type": fill_type,
            },
            **box,
        )
    return None


def _extract_theme(pptx_path: Path) -> dict[str, object]:
    theme: dict[str, object] = {"colors": {}, "fonts": []}
    with zipfile.ZipFile(pptx_path) as archive:
        theme_files = sorted(name for name in archive.namelist() if name.startswith("ppt/theme/theme"))
        if not theme_files:
            return theme
        root = ElementTree.fromstring(archive.read(theme_files[0]))

    colors: dict[str, str] = {}
    color_scheme = root.find(".//a:clrScheme", PPTX_NS)
    if color_scheme is not None:
        for node in color_scheme:
            child = next(iter(node), None)
            if child is not None:
                value = child.attrib.get("val") or child.attrib.get("lastClr")
                if value and re.fullmatch(r"[0-9A-Fa-f]{6}", value):
                    colors[node.tag.split("}")[-1]] = f"#{value.upper()}"

    fonts: list[str] = []
    for node in root.findall(".//a:latin", PPTX_NS):
        typeface = node.attrib.get("typeface", "").strip()
        if typeface and not typeface.startswith("+") and typeface not in fonts:
            fonts.append(typeface)
    theme["colors"] = colors
    theme["fonts"] = fonts
    return theme


def extract_presentation(pptx_path: str | Path, output_dir: str | Path) -> ExtractedDeck:
    source = Path(pptx_path).resolve()
    destination = Path(output_dir).resolve()
    assets_dir = destination / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    presentation = Presentation(source)
    slides: list[ExtractedSlide] = []
    for slide_number, slide in enumerate(presentation.slides, start=1):
        elements: list[SlideElement] = []
        for index, shape in enumerate(slide.shapes, start=1):
            try:
                extracted = _extract_shape(shape, assets_dir, slide_number, index)
            except (AttributeError, TypeError, ValueError, KeyError, OSError):
                continue
            if extracted:
                elements.append(extracted)

        title = None
        try:
            title_shape = slide.shapes.title
            title = title_shape.text.strip() if title_shape and title_shape.text else None
        except (AttributeError, TypeError, ValueError):
            pass
        notes = None
        try:
            notes = slide.notes_slide.notes_text_frame.text.strip() or None
        except (AttributeError, TypeError, ValueError):
            pass
        slides.append(ExtractedSlide(number=slide_number, title=title, notes=notes, elements=elements))

    deck = ExtractedDeck(
        source=str(source),
        width=presentation.slide_width,
        height=presentation.slide_height,
        slides=slides,
        theme=_extract_theme(source),
    )
    (destination / "content.json").write_text(
        json.dumps(deck.model_dump(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return deck
