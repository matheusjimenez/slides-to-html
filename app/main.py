from __future__ import annotations

import asyncio
import json
import shutil
import time
import uuid
import zipfile
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agents import AgentSuite
from agents.client import CallTelemetry, ClaudeClient
from config import settings
from extractor import extract_presentation, render_source_previews
from harness import SlideHarness, SlideRenderer
from models import EditRecord, ProgressEvent

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "app" / "static"
ASSETS_DIR = ROOT / "assets"
settings.output_dir.mkdir(parents=True, exist_ok=True)
settings.upload_dir.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Slides-to-HTML", version="1.0.0")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.mount("/assets", StaticFiles(directory=ASSETS_DIR), name="assets")
app.mount("/output", StaticFiles(directory=settings.output_dir), name="output")


class Job:
    def __init__(self, deck_id: str) -> None:
        self.deck_id = deck_id
        self.events: list[dict[str, object]] = []
        self.changed = asyncio.Event()
        self.done = False
        self.status = "running"
        self.task: asyncio.Task[None] | None = None

    async def publish(self, event: ProgressEvent) -> None:
        self.events.append(event.model_dump())
        self.changed.set()

    async def fail(self, message: str) -> None:
        self.events.append(
            ProgressEvent(
                deck_id=self.deck_id,
                stage="error",
                message=message,
                progress=1,
            ).model_dump()
        )
        self.done = True
        self.status = "error"
        self.changed.set()

    async def cancel_notice(self) -> None:
        self.events.append(
            ProgressEvent(
                deck_id=self.deck_id,
                stage="cancelled",
                message="Processamento cancelado.",
                progress=1,
            ).model_dump()
        )
        self.done = True
        self.status = "cancelled"
        self.changed.set()


jobs: dict[str, Job] = {}


async def _save_upload(upload: UploadFile, destination: Path) -> None:
    size = 0
    with destination.open("wb") as handle:
        while chunk := await upload.read(1024 * 1024):
            size += len(chunk)
            if size > settings.max_upload_mb * 1024 * 1024:
                handle.close()
                destination.unlink(missing_ok=True)
                raise HTTPException(413, f"Arquivo excede {settings.max_upload_mb} MB")
            handle.write(chunk)


async def _run_job(
    job: Job,
    pptx_path: Path,
    brand_assets: list[Path],
    brand_mode: str,
    resume: bool = False,
) -> None:
    try:
        deck_dir = settings.output_dir / job.deck_id
        deck = await asyncio.to_thread(extract_presentation, pptx_path, deck_dir)
        try:
            previews = await asyncio.to_thread(
                render_source_previews,
                pptx_path,
                deck_dir / "source",
            )
            for slide in deck.slides:
                if slide.number in previews:
                    slide.source_preview = str(previews[slide.number])
        except (OSError, TimeoutError):
            pass

        client = ClaudeClient()

        async def handle_call(telemetry: CallTelemetry) -> None:
            totals = client.usage
            await job.publish(
                ProgressEvent(
                    deck_id=job.deck_id,
                    stage="usage",
                    message=f"{telemetry.agent} · {telemetry.model}",
                    slide_number=telemetry.slide_number,
                    agent=telemetry.agent,
                    model=telemetry.model,
                    thinking=telemetry.thinking,
                    input_tokens=telemetry.input_tokens,
                    output_tokens=telemetry.output_tokens,
                    cost_usd=telemetry.cost_usd,
                    total_cost_usd=totals.get("cost_usd", 0.0),
                    total_tokens=int(totals.get("input_tokens", 0) + totals.get("output_tokens", 0)),
                )
            )

        client.on_call = handle_call
        agents = AgentSuite(client)
        harness = SlideHarness(agents, progress=job.publish)
        report = await harness.run(
            deck_id=job.deck_id,
            deck=deck,
            brand_assets=brand_assets,
            brand_mode=brand_mode,
            resume=resume,
        )
        job.done = True
        if report.cancelled:
            job.status = "cancelled"
        elif report.failed_slides:
            job.status = "error"
        else:
            job.status = "done"
        job.changed.set()
    except asyncio.CancelledError:
        await job.cancel_notice()
    except Exception as exc:
        await job.fail(f"{type(exc).__name__}: {exc}")


@app.get("/")
async def home() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/decks", status_code=202)
async def create_deck(
    pptx: Annotated[UploadFile, File(description="Arquivo PowerPoint .pptx")],
    brand_mode: Annotated[str, Form()] = "merge",
    brand_assets: Annotated[list[UploadFile] | None, File()] = None,
) -> JSONResponse:
    if brand_mode not in {"extract", "upload", "merge"}:
        raise HTTPException(422, "brand_mode deve ser extract, upload ou merge")
    if not pptx.filename or Path(pptx.filename).suffix.lower() != ".pptx":
        raise HTTPException(415, "Envie um arquivo .pptx válido")

    deck_id = uuid.uuid4().hex[:12]
    upload_dir = settings.upload_dir / deck_id
    upload_dir.mkdir(parents=True, exist_ok=False)
    pptx_path = upload_dir / "source.pptx"
    try:
        await _save_upload(pptx, pptx_path)
        if not zipfile.is_zipfile(pptx_path):
            raise HTTPException(415, "O arquivo enviado não é um PPTX válido")

        saved_assets: list[Path] = []
        for index, asset in enumerate(brand_assets or []):
            if not asset.filename:
                continue
            suffix = Path(asset.filename).suffix.lower()
            if suffix not in {".png", ".jpg", ".jpeg", ".webp", ".svg", ".ttf", ".otf", ".woff", ".woff2"}:
                raise HTTPException(415, f"Asset de marca não suportado: {suffix}")
            destination = upload_dir / f"brand-{index:02d}{suffix}"
            await _save_upload(asset, destination)
            saved_assets.append(destination)

        # Persistido para permitir retomar o processamento com os mesmos parâmetros.
        (upload_dir / "meta.json").write_text(
            json.dumps({"brand_mode": brand_mode}, ensure_ascii=False), encoding="utf-8"
        )
    except Exception:
        shutil.rmtree(upload_dir, ignore_errors=True)
        raise

    job = Job(deck_id)
    jobs[deck_id] = job
    job.task = asyncio.create_task(_run_job(job, pptx_path, saved_assets, brand_mode))
    return JSONResponse(
        {"deck_id": deck_id, "events_url": f"/api/decks/{deck_id}/events"},
        status_code=202,
    )


@app.post("/api/decks/{deck_id}/cancel")
async def cancel_deck(deck_id: str) -> dict[str, str]:
    job = jobs.get(deck_id)
    if not job:
        raise HTTPException(404, "Deck não encontrado")
    if job.done:
        raise HTTPException(409, "Este processamento já foi finalizado")
    if job.task and not job.task.done():
        job.task.cancel()
    return {"status": "cancelling"}


@app.post("/api/decks/{deck_id}/resume", status_code=202)
async def resume_deck(deck_id: str) -> JSONResponse:
    upload_dir = settings.upload_dir / deck_id
    pptx_path = upload_dir / "source.pptx"
    if not pptx_path.exists():
        raise HTTPException(404, "Deck não encontrado para retomada")
    job = jobs.get(deck_id)
    if job and not job.done:
        raise HTTPException(409, "Este deck ainda está em processamento")

    brand_assets = sorted(path for path in upload_dir.glob("brand-*.*") if path.is_file())
    brand_mode = "merge"
    meta_path = upload_dir / "meta.json"
    if meta_path.exists():
        try:
            brand_mode = json.loads(meta_path.read_text(encoding="utf-8")).get("brand_mode", "merge")
        except (json.JSONDecodeError, OSError):
            pass

    new_job = Job(deck_id)
    jobs[deck_id] = new_job
    new_job.task = asyncio.create_task(
        _run_job(new_job, pptx_path, brand_assets, brand_mode, resume=True)
    )
    return JSONResponse(
        {"deck_id": deck_id, "events_url": f"/api/decks/{deck_id}/events"},
        status_code=202,
    )


@app.get("/api/meta")
async def meta() -> dict[str, object]:
    def resolved(override: str, *, vision: bool) -> str:
        fallback = settings.anthropic_vision_model if vision else settings.anthropic_text_model
        return override or fallback

    return {
        "text_model": settings.anthropic_text_model,
        "vision_model": settings.anthropic_vision_model,
        "max_iterations": settings.max_iterations,
        "min_score": settings.min_score,
        "max_concurrent_slides": settings.max_concurrent_slides,
        "enable_thinking": settings.enable_thinking,
        "enable_thinking_reviewer": settings.enable_thinking_reviewer,
        "thinking_budget_tokens": settings.thinking_budget_tokens,
        "agents": [
            {
                "name": "Brand Curator",
                "phase": "brand",
                "model": resolved(settings.model_brand_curator, vision=True),
            },
            {
                "name": "Design System",
                "phase": "design_system",
                "model": resolved(settings.model_design_system, vision=False),
            },
            {"name": "OCR", "phase": "ocr", "model": resolved(settings.model_ocr, vision=True)},
            {
                "name": "Content Strategist",
                "phase": "strategy",
                "model": resolved(settings.model_content_strategist, vision=False),
            },
            {"name": "Designer", "phase": "wave1", "model": resolved(settings.model_designer, vision=False)},
            {
                "name": "Reviewer (Diretor de Arte)",
                "phase": "wave3",
                "model": resolved(settings.model_reviewer, vision=True),
            },
            {
                "name": "Brand Guardian",
                "phase": "guardian",
                "model": resolved(settings.model_brand_guardian, vision=True),
            },
        ],
    }


_edit_agents: AgentSuite | None = None


def _get_edit_agents() -> AgentSuite:
    global _edit_agents
    if _edit_agents is None:
        _edit_agents = AgentSuite(ClaudeClient())
    return _edit_agents


class EditRequest(BaseModel):
    instruction: str


class ManualSaveRequest(BaseModel):
    html: str


def _slide_paths(deck_id: str, slide_number: int) -> tuple[Path, Path]:
    deck_dir = settings.output_dir / deck_id
    slide_dir = deck_dir / "slides" / f"{slide_number:02d}"
    return deck_dir, slide_dir


def _ensure_slide_exists(deck_dir: Path, slide_dir: Path) -> None:
    html_path = slide_dir / "final.html"
    design_system_path = deck_dir / "design-system.css"
    report_path = deck_dir / "report.json"
    if not html_path.exists() or not design_system_path.exists() or not report_path.exists():
        raise HTTPException(404, "Slide ou deck não encontrado. Finalize o processamento primeiro.")


async def _persist_slide_html(
    deck_id: str,
    slide_number: int,
    html: str,
    instruction: str,
) -> dict[str, object]:
    """Grava uma nova versão do HTML do slide, re-renderiza e promove a final.html/final.png."""
    deck_dir, slide_dir = _slide_paths(deck_id, slide_number)
    report_path = deck_dir / "report.json"

    edit_index = len(list(slide_dir.glob("edit-*.html"))) + 1
    new_html_path = slide_dir / f"edit-{edit_index}.html"
    new_html_path.write_text(html, encoding="utf-8")
    new_screenshot_path = slide_dir / f"edit-{edit_index}.png"

    async with SlideRenderer() as renderer:
        diagnostics = await renderer.render(new_html_path, new_screenshot_path)
    warnings = SlideHarness.automatic_fixes(diagnostics)

    shutil.copyfile(new_html_path, slide_dir / "final.html")
    shutil.copyfile(new_screenshot_path, slide_dir / "final.png")

    edit_record = EditRecord(
        instruction=instruction,
        html_path=str(new_html_path),
        screenshot_path=str(new_screenshot_path),
        warnings=warnings,
        created_at=time.time(),
    )
    report_data = json.loads(report_path.read_text(encoding="utf-8"))
    for slide_data in report_data.get("slides", []):
        if slide_data.get("slide_number") == slide_number:
            slide_data.setdefault("edits", []).append(edit_record.model_dump())
            break
    report_path.write_text(json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "slide_number": slide_number,
        "screenshot_url": f"/output/{deck_id}/slides/{slide_number:02d}/final.png",
        "warnings": warnings,
        "instruction": instruction,
    }


@app.post("/api/decks/{deck_id}/slides/{slide_number}/edit")
async def edit_slide(deck_id: str, slide_number: int, payload: EditRequest) -> dict[str, object]:
    instruction = payload.instruction.strip()
    if not instruction:
        raise HTTPException(422, "Descreva o ajuste desejado.")
    if len(instruction) > 2000:
        raise HTTPException(422, "Instrução muito longa (máximo 2000 caracteres).")

    deck_dir, slide_dir = _slide_paths(deck_id, slide_number)
    _ensure_slide_exists(deck_dir, slide_dir)

    current_html = (slide_dir / "final.html").read_text(encoding="utf-8")
    design_system_css = (deck_dir / "design-system.css").read_text(encoding="utf-8")

    try:
        agents = _get_edit_agents()
        new_html = await agents.edit_slide(
            html=current_html,
            design_system_css=design_system_css,
            instruction=instruction,
            slide_number=slide_number,
        )
    except Exception as exc:
        raise HTTPException(502, f"Falha ao aplicar o ajuste: {exc}") from exc

    return await _persist_slide_html(deck_id, slide_number, new_html, instruction)


@app.post("/api/decks/{deck_id}/slides/{slide_number}/manual-save")
async def manual_save_slide(
    deck_id: str,
    slide_number: int,
    payload: ManualSaveRequest,
) -> dict[str, object]:
    if not payload.html.strip():
        raise HTTPException(422, "O HTML do slide não pode estar vazio.")

    deck_dir, slide_dir = _slide_paths(deck_id, slide_number)
    _ensure_slide_exists(deck_dir, slide_dir)

    return await _persist_slide_html(deck_id, slide_number, payload.html, instruction="Edição manual")


@app.get("/editor/{deck_id}/{slide_number}")
async def editor_page(deck_id: str, slide_number: int) -> FileResponse:
    return FileResponse(STATIC_DIR / "editor.html")


@app.get("/api/decks/{deck_id}")
async def deck_status(deck_id: str) -> dict[str, object]:
    job = jobs.get(deck_id)
    report_path = settings.output_dir / deck_id / "report.json"
    if report_path.exists() and (not job or job.done):
        return json.loads(report_path.read_text(encoding="utf-8"))
    if not job:
        raise HTTPException(404, "Deck não encontrado")
    return {"deck_id": deck_id, "done": job.done, "status": job.status, "events": job.events}


@app.get("/api/decks/{deck_id}/events")
async def deck_events(deck_id: str) -> StreamingResponse:
    job = jobs.get(deck_id)
    if not job:
        raise HTTPException(404, "Deck não encontrado")

    async def stream():
        cursor = 0
        while True:
            while cursor < len(job.events):
                yield f"data: {json.dumps(job.events[cursor], ensure_ascii=False)}\n\n"
                cursor += 1
            if job.done:
                break
            job.changed.clear()
            try:
                await asyncio.wait_for(job.changed.wait(), timeout=15)
            except TimeoutError:
                yield ": keep-alive\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")
