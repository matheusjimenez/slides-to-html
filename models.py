from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field


class TextRun(BaseModel):
    text: str
    bold: bool | None = None
    italic: bool | None = None
    font_size_pt: float | None = None
    font_name: str | None = None
    color: str | None = None


class SlideElement(BaseModel):
    kind: Literal["text", "table", "image", "shape"]
    x: float
    y: float
    width: float
    height: float
    text: str | None = None
    runs: list[TextRun] = Field(default_factory=list)
    table: list[list[str]] | None = None
    asset_path: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ExtractedSlide(BaseModel):
    number: int
    title: str | None = None
    notes: str | None = None
    elements: list[SlideElement] = Field(default_factory=list)
    source_preview: str | None = None


class ExtractedDeck(BaseModel):
    source: str
    width: int
    height: int
    slides: list[ExtractedSlide]
    theme: dict[str, Any] = Field(default_factory=dict)


class BrandProfile(BaseModel):
    name: str = "MedCof"
    primary: str = "#123B5D"
    secondary: str = "#19A7A0"
    accent: str = "#E9B949"
    background: str = "#F5F8FA"
    surface: str = "#FFFFFF"
    text: str = "#102A43"
    muted_text: str = "#486581"
    fonts: list[str] = Field(default_factory=lambda: ["Inter", "Arial", "sans-serif"])
    logos: list[str] = Field(default_factory=list)
    guidance: list[str] = Field(default_factory=list)


class SlideBrief(BaseModel):
    slide_number: int
    title: str
    narrative: str
    layout: str
    content_blocks: list[dict[str, Any]]
    assets: list[str] = Field(default_factory=list)


class ReviewResult(BaseModel):
    approved: bool
    score: float = Field(ge=0, le=10)
    critique: str
    css_fixes: list[str] = Field(default_factory=list)
    categories: dict[str, float] = Field(default_factory=dict)


class AttemptRecord(BaseModel):
    iteration: int
    html_path: str
    screenshot_path: str
    score: float
    approved: bool
    critique: str
    css_fixes: list[str]
    duration_seconds: float
    visual_review: bool = True


class EditRecord(BaseModel):
    instruction: str
    html_path: str
    screenshot_path: str
    warnings: list[str] = Field(default_factory=list)
    created_at: float


class SlideReport(BaseModel):
    slide_number: int
    approved: bool
    best_score: float
    best_html_path: str
    best_screenshot_path: str
    source_preview_path: str | None = None
    content_status: Literal["content", "empty"] = "content"
    duration_seconds: float = 0
    attempts: list[AttemptRecord]
    edits: list[EditRecord] = Field(default_factory=list)
    recovered: bool = False


class DeckReport(BaseModel):
    deck_id: str
    source: str
    design_system_path: str
    slides: list[SlideReport]
    brand_review: dict[str, Any] = Field(default_factory=dict)
    final_deck_path: str | None = None
    cancelled: bool = False
    failed_slides: list[int] = Field(default_factory=list)
    total_slides: int = 0
    elapsed_seconds: float = 0
    usage: dict[str, Any] = Field(default_factory=dict)


class ProgressEvent(BaseModel):
    deck_id: str
    stage: str
    message: str
    slide_number: int | None = None
    progress: float = 0
    preview_url: str | None = None
    iteration: int | None = None
    max_iterations: int | None = None
    total_slides: int | None = None
    slides_completed: int | None = None
    elapsed_seconds: float | None = None
    score: float | None = None
    agent: str | None = None
    model: str | None = None
    thinking: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    total_cost_usd: float | None = None
    total_tokens: int | None = None


def relative_to_output(path: Path, output_dir: Path) -> str:
    return str(path.resolve().relative_to(output_dir.resolve()))
