from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def render_source_previews(pptx_path: Path, output_dir: Path) -> dict[int, Path]:
    """Render original slides when LibreOffice and pdftoppm are available."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    pdftoppm = shutil.which("pdftoppm")
    if not soffice or not pdftoppm:
        return {}

    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(
            [
                soffice,
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                str(output_dir),
                str(pptx_path),
            ],
            check=True,
            capture_output=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    pdf_path = output_dir / f"{pptx_path.stem}.pdf"
    if not pdf_path.exists():
        return {}
    try:
        subprocess.run(
            [pdftoppm, "-png", "-r", "144", str(pdf_path), str(output_dir / "slide")],
            check=True,
            capture_output=True,
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    previews: dict[int, Path] = {}
    for path in sorted(output_dir.glob("slide-*.png")):
        try:
            number = int(path.stem.rsplit("-", 1)[-1])
        except ValueError:
            continue
        destination = output_dir / f"slide-{number:02d}.png"
        if path != destination:
            path.replace(destination)
        previews[number] = destination
    pdf_path.unlink(missing_ok=True)
    return previews
