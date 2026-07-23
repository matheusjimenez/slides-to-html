from __future__ import annotations

import asyncio
import json
import shutil
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from agents.pipeline import AgentSuite, BrandGuardianResult, OCRResult
from config import Settings, settings
from harness.renderer import SlideRenderer
from harness.wcag import audit_text_contrast
from models import (
    AttemptRecord,
    DeckReport,
    ExtractedDeck,
    ExtractedSlide,
    ProgressEvent,
    ReviewResult,
    SlideReport,
)

ProgressCallback = Callable[[ProgressEvent], Awaitable[None]]


async def _noop_progress(_: ProgressEvent) -> None:
    return None


class SlideHarness:
    def __init__(
        self,
        agents: AgentSuite,
        *,
        config: Settings = settings,
        progress: ProgressCallback = _noop_progress,
    ) -> None:
        self.agents = agents
        self.config = config
        self.progress = progress
        self._results: dict[int, SlideReport] = {}
        self._failed: dict[int, str] = {}
        self._completed_count = 0
        self._cancelled = False
        self._resume = False
        self._deck_started_at = 0.0

    def _elapsed(self) -> float:
        return round(time.perf_counter() - self._deck_started_at, 3)

    async def _emit(
        self,
        deck_id: str,
        stage: str,
        message: str,
        *,
        slide_number: int | None = None,
        progress: float = 0,
        preview_url: str | None = None,
        iteration: int | None = None,
        max_iterations: int | None = None,
        total_slides: int | None = None,
        score: float | None = None,
    ) -> None:
        await self.progress(
            ProgressEvent(
                deck_id=deck_id,
                stage=stage,
                message=message,
                slide_number=slide_number,
                progress=progress,
                preview_url=preview_url,
                iteration=iteration,
                max_iterations=max_iterations,
                total_slides=total_slides,
                slides_completed=self._completed_count,
                elapsed_seconds=self._elapsed(),
                score=score,
            )
        )

    async def _ocr_slide(self, slide: ExtractedSlide) -> dict[str, OCRResult]:
        results: dict[str, OCRResult] = {}
        for element in slide.elements:
            if element.kind == "image" and element.asset_path:
                path = Path(element.asset_path)
                if path.exists():
                    results[element.asset_path] = await self.agents.ocr(path, slide_number=slide.number)
        return results

    @staticmethod
    def _slide_has_content(slide: ExtractedSlide, ocr: dict[str, OCRResult]) -> bool:
        if slide.notes and slide.notes.strip():
            return True
        for element in slide.elements:
            if element.kind == "text" and element.text and element.text.strip():
                return True
            if element.kind == "table" and any(
                cell.strip() for row in (element.table or []) for cell in row
            ):
                return True
        for result in ocr.values():
            if (result.text and result.text.strip()) or result.labels:
                return True
        return False

    @staticmethod
    def _render_empty_slide_html(slide: ExtractedSlide, design_system_css: str) -> str:
        return f"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Slide {slide.number} - sem conteúdo extraído</title>
<style>
{design_system_css}
.slide {{ align-items: center; justify-content: center; }}
.empty-slide {{ display: flex; flex-direction: column; align-items: center; gap: 16px; text-align: center; }}
.empty-slide .index {{ font-family: var(--font-switzer); font-size: 128px; font-weight: 600;
  line-height: 1; color: var(--color-brand); opacity: 0.14; }}
.empty-slide .eyebrow {{ text-transform: uppercase; letter-spacing: 0.24em;
  color: var(--color-text-secondary); }}
</style></head>
<body>
<main class="slide">
  <section class="empty-slide">
    <span class="index">{slide.number:02d}</span>
    <p class="eyebrow body-medium-strong">Slide sem conteúdo extraído do PPTX original</p>
  </section>
</main>
</body></html>"""

    async def _process_empty_slide(
        self,
        *,
        deck_id: str,
        slide_dir: Path,
        slide: ExtractedSlide,
        design_system_css: str,
        renderer: SlideRenderer,
        total_slides: int,
        started: float,
    ) -> SlideReport:
        await self._emit(
            deck_id, "empty", "Nenhum conteúdo extraível — aplicando divisor padrão do design system",
            slide_number=slide.number, total_slides=total_slides,
        )
        html = self._render_empty_slide_html(slide, design_system_css)
        html_path = slide_dir / "final.html"
        html_path.write_text(html, encoding="utf-8")
        screenshot_path = slide_dir / "final.png"
        await renderer.render(html_path, screenshot_path)
        report = SlideReport(
            slide_number=slide.number,
            approved=True,
            best_score=0,
            best_html_path=str(html_path),
            best_screenshot_path=str(screenshot_path),
            source_preview_path=slide.source_preview,
            content_status="empty",
            duration_seconds=round(time.perf_counter() - started, 3),
            attempts=[],
        )
        self._persist_slide_report(slide_dir, report)
        self._results[slide.number] = report
        self._completed_count += 1
        await self._emit(
            deck_id, "slide_complete", "Divisor aplicado (sem conteúdo detectável)",
            slide_number=slide.number, total_slides=total_slides,
            progress=self._completed_count / total_slides,
            preview_url=f"/output/{deck_id}/slides/{slide.number:02d}/final.png",
        )
        return report

    @staticmethod
    def _persist_slide_report(slide_dir: Path, report: SlideReport) -> None:
        (slide_dir / "slide-report.json").write_text(
            json.dumps(report.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8"
        )

    @staticmethod
    def _load_previous_slide_report(slide_dir: Path) -> SlideReport | None:
        """Recupera o SlideReport persistido por uma execução anterior, se completo."""
        report_path = slide_dir / "slide-report.json"
        required = (report_path, slide_dir / "final.html", slide_dir / "final.png")
        if not all(path.exists() for path in required):
            return None
        try:
            report = SlideReport.model_validate_json(report_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return None
        report.recovered = True
        return report

    @staticmethod
    def automatic_fixes(diagnostics: dict[str, Any]) -> list[str]:
        failures = audit_text_contrast(diagnostics.get("textStyles", []))
        fixes = [
            (
                f"Ajuste o contraste de {failure['selector']} ('{failure['text']}'): "
                f"razão {failure['ratio']}:1, mínimo {failure['minimum']}:1."
            )
            for failure in failures
        ]
        if diagnostics.get("bodyOverflow"):
            fixes.append(
                "Elimine todo overflow do body; o slide deve ocupar exatamente 1920x1080 sem rolagem."
            )
        for overflow in diagnostics.get("overflowing", [])[:5]:
            fixes.append(
                f"Corrija overflow em {overflow['tag']}.{overflow['className']}; "
                f"client={overflow['client']}, scroll={overflow['scroll']}."
            )
        return fixes

    async def _process_slide(
        self,
        *,
        deck_id: str,
        deck_dir: Path,
        slide: ExtractedSlide,
        design_system_css: str,
        renderer: SlideRenderer,
        semaphore: asyncio.Semaphore,
        total_slides: int,
    ) -> SlideReport:
        async with semaphore:
            started = time.perf_counter()
            slide_dir = deck_dir / "slides" / f"{slide.number:02d}"
            slide_dir.mkdir(parents=True, exist_ok=True)

            if self._resume:
                recovered = self._load_previous_slide_report(slide_dir)
                if recovered is not None:
                    self._results[slide.number] = recovered
                    self._completed_count += 1
                    await self._emit(
                        deck_id, "slide_complete", "Recuperado de execução anterior",
                        slide_number=slide.number, total_slides=total_slides,
                        progress=self._completed_count / total_slides,
                        preview_url=f"/output/{deck_id}/slides/{slide.number:02d}/final.png",
                        score=recovered.best_score,
                    )
                    return recovered

            await self._emit(
                deck_id, "strategy", "Estruturando narrativa", slide_number=slide.number,
                total_slides=total_slides,
            )
            ocr = await self._ocr_slide(slide)

            if not self._slide_has_content(slide, ocr):
                return await self._process_empty_slide(
                    deck_id=deck_id, slide_dir=slide_dir, slide=slide,
                    design_system_css=design_system_css, renderer=renderer,
                    total_slides=total_slides, started=started,
                )

            brief = await self.agents.create_brief(slide, ocr)

            attempts: list[AttemptRecord] = []
            previous_html: str | None = None
            requested_fixes: list[str] = []
            for iteration in range(1, self.config.max_iterations + 1):
                iteration_started = time.perf_counter()
                await self._emit(
                    deck_id, "wave1", f"Onda 1: gerando código, tentativa {iteration}",
                    slide_number=slide.number, iteration=iteration,
                    max_iterations=self.config.max_iterations, total_slides=total_slides,
                )
                html = await self.agents.design_slide(
                    brief=brief,
                    design_system_css=design_system_css,
                    previous_html=previous_html,
                    fixes=requested_fixes,
                )
                html_path = slide_dir / f"attempt-{iteration}.html"
                html_path.write_text(html, encoding="utf-8")

                await self._emit(
                    deck_id, "wave2", f"Onda 2: renderizando tentativa {iteration}",
                    slide_number=slide.number, iteration=iteration,
                    max_iterations=self.config.max_iterations, total_slides=total_slides,
                )
                screenshot_path = slide_dir / f"attempt-{iteration}.png"
                diagnostics = await renderer.render(html_path, screenshot_path)
                automatic_fixes = self.automatic_fixes(diagnostics)
                visual_review = not (automatic_fixes and iteration < self.config.max_iterations)

                if not visual_review:
                    review = ReviewResult(
                        approved=False,
                        score=0,
                        critique="Falha na validação determinística antes da revisão visual.",
                        css_fixes=automatic_fixes,
                    )
                else:
                    await self._emit(
                        deck_id, "wave3", f"Onda 3: revisão visual, tentativa {iteration}",
                        slide_number=slide.number, iteration=iteration,
                        max_iterations=self.config.max_iterations, total_slides=total_slides,
                        preview_url=f"/output/{deck_id}/slides/{slide.number:02d}/attempt-{iteration}.png",
                    )
                    review = await self.agents.review_slide(screenshot_path, slide.number)
                    review.approved = review.approved and review.score >= self.config.min_score
                    if automatic_fixes:
                        review.approved = False
                        review.css_fixes.extend(automatic_fixes)

                attempts.append(
                    AttemptRecord(
                        iteration=iteration,
                        html_path=str(html_path),
                        screenshot_path=str(screenshot_path),
                        score=review.score,
                        approved=review.approved,
                        critique=review.critique,
                        css_fixes=review.css_fixes,
                        duration_seconds=round(time.perf_counter() - iteration_started, 3),
                        visual_review=visual_review,
                    )
                )
                if review.approved:
                    break
                previous_html = html
                requested_fixes = review.css_fixes

            best = max(attempts, key=lambda attempt: (attempt.score, attempt.iteration))
            final_html = slide_dir / "final.html"
            final_png = slide_dir / "final.png"
            shutil.copyfile(best.html_path, final_html)
            shutil.copyfile(best.screenshot_path, final_png)
            report = SlideReport(
                slide_number=slide.number,
                approved=best.approved,
                best_score=best.score,
                best_html_path=str(final_html),
                best_screenshot_path=str(final_png),
                source_preview_path=slide.source_preview,
                content_status="content",
                duration_seconds=round(time.perf_counter() - started, 3),
                attempts=attempts,
            )
            self._persist_slide_report(slide_dir, report)
            self._results[slide.number] = report
            self._completed_count += 1
            await self._emit(
                deck_id, "slide_complete", f"Slide concluído com nota {best.score:.1f}",
                slide_number=slide.number, total_slides=total_slides,
                progress=self._completed_count / total_slides,
                preview_url=f"/output/{deck_id}/slides/{slide.number:02d}/final.png",
                score=best.score,
            )
            return report

    async def _process_slide_safe(
        self,
        *,
        deck_id: str,
        deck_dir: Path,
        slide: ExtractedSlide,
        design_system_css: str,
        renderer: SlideRenderer,
        semaphore: asyncio.Semaphore,
        total_slides: int,
    ) -> SlideReport | None:
        """Isola falhas por slide para que uma exceção não derrube o deck inteiro."""
        try:
            return await self._process_slide(
                deck_id=deck_id, deck_dir=deck_dir, slide=slide,
                design_system_css=design_system_css, renderer=renderer,
                semaphore=semaphore, total_slides=total_slides,
            )
        except Exception as exc:
            self._failed[slide.number] = f"{type(exc).__name__}: {exc}"
            await self._emit(
                deck_id, "slide_error", f"Falha no slide: {type(exc).__name__}: {exc}",
                slide_number=slide.number, total_slides=total_slides,
                progress=self._completed_count / max(total_slides, 1),
            )
            return None

    @staticmethod
    def _write_index(deck_dir: Path, reports: list[SlideReport]) -> Path:
        frames = "\n".join(
            f'<iframe class="slide-frame" src="slides/{report.slide_number:02d}/final.html" '
            f'title="Slide {report.slide_number}" loading="lazy"></iframe>'
            for report in reports
        )
        index = deck_dir / "index.html"
        index.write_text(
            f"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Deck redesenhado</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#07111c;color:#fff;font-family:Inter,Arial,sans-serif}}
.deck{{display:grid;gap:32px;padding:32px;justify-content:center}}
.slide-frame{{width:min(calc(100vw - 64px),1600px);aspect-ratio:16/9;border:0;
border-radius:12px;background:#fff;box-shadow:0 24px 80px #0008}}
</style></head><body><main class="deck">{frames}</main></body></html>""",
            encoding="utf-8",
        )
        return index

    async def run(
        self,
        *,
        deck_id: str,
        deck: ExtractedDeck,
        brand_assets: list[Path] | None = None,
        brand_mode: str = "merge",
        resume: bool = False,
    ) -> DeckReport:
        self._deck_started_at = time.perf_counter()
        self._results = {}
        self._failed = {}
        self._completed_count = 0
        self._cancelled = False
        self._resume = resume
        total_slides = len(deck.slides)

        deck_dir = self.config.output_dir / deck_id
        deck_dir.mkdir(parents=True, exist_ok=True)
        design_system_path = deck_dir / "design-system.css"
        design_system_css = ""

        try:
            await self._emit(
                deck_id, "extract", f"{total_slides} slide(s) detectado(s) no PPTX original",
                total_slides=total_slides,
            )
            if resume and design_system_path.exists():
                design_system_css = design_system_path.read_text(encoding="utf-8")
            if resume and design_system_css.strip():
                await self._emit(
                    deck_id, "brand", "Identidade visual recuperada de execução anterior",
                    total_slides=total_slides,
                )
            else:
                await self._emit(
                    deck_id, "brand", "Construindo identidade visual", total_slides=total_slides,
                )
                brand = await self.agents.curate_brand(
                    theme=deck.theme,
                    brand_assets=brand_assets or [],
                    mode=brand_mode,
                )
                (deck_dir / "brand.json").write_text(
                    json.dumps(brand.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8"
                )
                design_system_css = await self.agents.create_design_system(brand)
                design_system_path.write_text(design_system_css, encoding="utf-8")

            semaphore = asyncio.Semaphore(self.config.max_concurrent_slides)
            async with SlideRenderer() as renderer:
                await asyncio.gather(
                    *[
                        self._process_slide_safe(
                            deck_id=deck_id,
                            deck_dir=deck_dir,
                            slide=slide,
                            design_system_css=design_system_css,
                            renderer=renderer,
                            semaphore=semaphore,
                            total_slides=total_slides,
                        )
                        for slide in deck.slides
                    ]
                )
        except asyncio.CancelledError:
            self._cancelled = True
            await self._emit(
                deck_id, "cancelled", "Processamento cancelado pelo usuário",
                total_slides=total_slides, progress=self._completed_count / max(total_slides, 1),
            )

        reports = [self._results[number] for number in sorted(self._results)]
        failed_slides = sorted(self._failed)
        screenshots = [
            Path(report.best_screenshot_path) for report in reports if report.content_status == "content"
        ]

        if self._cancelled or failed_slides or not screenshots:
            guardian = BrandGuardianResult(
                approved=False,
                score=0,
                summary="Revisão de consistência não executada (processamento cancelado ou incompleto).",
                slides_to_revisit=[],
            )
        else:
            await self._emit(
                deck_id, "guardian", "Verificando consistência do deck", total_slides=total_slides,
            )
            guardian = await self.agents.review_deck(screenshots)

        index = self._write_index(deck_dir, reports)
        elapsed = self._elapsed()
        report = DeckReport(
            deck_id=deck_id,
            source=deck.source,
            design_system_path=str(design_system_path),
            slides=reports,
            brand_review=guardian.model_dump(),
            final_deck_path=str(index),
            cancelled=self._cancelled,
            failed_slides=failed_slides,
            total_slides=total_slides,
            elapsed_seconds=elapsed,
            usage={"totals": self.agents.client.usage, "by_model": self.agents.client.usage_by_model},
        )
        (deck_dir / "report.json").write_text(
            json.dumps(report.model_dump(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if self._cancelled:
            final_stage, final_message = "cancelled", "Processamento cancelado."
        elif failed_slides:
            final_stage = "error"
            count = len(failed_slides)
            verb = "slides falharam" if count > 1 else "slide falhou"
            final_message = (
                f"{count} {verb} durante o processamento. "
                "O progresso foi salvo — você pode retomar de onde parou."
            )
        else:
            final_stage, final_message = "complete", "Deck concluído"
        await self._emit(
            deck_id,
            final_stage,
            final_message,
            progress=1 if final_stage == "complete" else self._completed_count / max(total_slides, 1),
            total_slides=total_slides,
        )
        return report
