from __future__ import annotations

from pathlib import Path
from typing import Any

from playwright.async_api import Browser, Playwright, async_playwright


class SlideRenderer:
    def __init__(self, width: int = 1920, height: int = 1080) -> None:
        self.width = width
        self.height = height
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None

    async def __aenter__(self) -> SlideRenderer:
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(headless=True)
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def render(self, html_path: Path, screenshot_path: Path) -> dict[str, Any]:
        if not self._browser:
            raise RuntimeError("SlideRenderer deve ser usado como context manager")
        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        context = await self._browser.new_context(
            viewport={"width": self.width, "height": self.height},
            device_scale_factor=1,
        )
        page = await context.new_page()
        console_errors: list[str] = []
        page.on(
            "console",
            lambda message: console_errors.append(message.text) if message.type == "error" else None,
        )
        page.on("pageerror", lambda error: console_errors.append(str(error)))

        await page.goto(html_path.resolve().as_uri(), wait_until="networkidle")
        await page.evaluate("document.fonts.ready")
        await page.screenshot(path=str(screenshot_path), full_page=False, animations="disabled")
        diagnostics = await page.evaluate(
            """() => {
                const root = document.querySelector('.slide') || document.body;
                const all = [...document.querySelectorAll('*')];
                const overflowing = all.filter(el =>
                    el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1
                ).map(el => ({
                    tag: el.tagName.toLowerCase(),
                    className: String(el.className || ''),
                    client: [el.clientWidth, el.clientHeight],
                    scroll: [el.scrollWidth, el.scrollHeight]
                })).slice(0, 20);
                const effectiveBackground = (el) => {
                    let current = el;
                    while (current) {
                        const color = getComputedStyle(current).backgroundColor;
                        if (color && color !== 'rgba(0, 0, 0, 0)' && color !== 'transparent') return color;
                        current = current.parentElement;
                    }
                    return 'rgb(255, 255, 255)';
                };
                const textStyles = all.filter(el =>
                    [...el.childNodes].some(node =>
                        node.nodeType === Node.TEXT_NODE && node.textContent.trim()
                    )
                ).map(el => {
                    const style = getComputedStyle(el);
                    return {
                        selector: `${el.tagName.toLowerCase()}.${
                            String(el.className || '').trim().replaceAll(' ', '.')
                        }`,
                        text: el.textContent.trim().slice(0, 80),
                        color: style.color,
                        background: effectiveBackground(el),
                        font_size: parseFloat(style.fontSize),
                        bold: Number(style.fontWeight) >= 700
                    };
                });
                return {
                    viewport: [window.innerWidth, window.innerHeight],
                    root: [root.getBoundingClientRect().width, root.getBoundingClientRect().height],
                    bodyOverflow: document.body.scrollWidth > innerWidth ||
                        document.body.scrollHeight > innerHeight,
                    overflowing,
                    textStyles
                };
            }"""
        )
        diagnostics["console_errors"] = console_errors
        await context.close()
        return diagnostics
