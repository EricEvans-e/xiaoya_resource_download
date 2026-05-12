"""Browser-based page renderer for Xiaoya document slide viewers.

Uses Playwright (sync API) to open a document preview page in Chromium,
navigate through every slide inside the OW365 iframe, and screenshot
each one individually.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from .config import BASE_URL
from .utils import ensure_dir

logger = logging.getLogger(__name__)

# Pattern to match "第 X 张幻灯片，共 N 张" in the OW365 viewer
_SLIDE_INFO_PATTERN = re.compile(r"共\s*(\d+)\s*张")
_SLIDE_CURRENT_PATTERN = re.compile(r"第\s*(\d+)\s*张")


class PageRenderer:
    """Use Playwright to screenshot document pages from the Xiaoya viewer.

    Handles the OW365 (Office Web 365) iframe-based PPTX viewer that
    Xiaoya uses to render documents.

    Parameters
    ----------
    config:
        Full configuration dictionary.
    """

    def __init__(self, config: dict[str, Any]) -> None:
        browser_cfg: dict[str, Any] = config.get("browser", {})
        self._headless: bool = browser_cfg.get("headless", True)
        self._viewport_width: int = browser_cfg.get("viewport_width", 1920)
        self._viewport_height: int = browser_cfg.get("viewport_height", 1080)
        self._wait_ms: int = browser_cfg.get("wait_after_scroll_ms", 2000)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def render_document(
        self,
        page_url: str,
        output_dir: str,
        cookie_str: str,
    ) -> tuple[list[str], str]:
        """Open a document preview page and screenshot every slide.

        Parameters
        ----------
        page_url:
            Full URL of the document preview page on the Xiaoya platform.
        output_dir:
            Directory where ``page_NNN.png`` files will be written.
        cookie_str:
            Raw ``Cookie`` header string.

        Returns
        -------
        tuple[list[str], str]
            A tuple of (sorted list of absolute paths to saved PNG screenshots,
            document name extracted from the page, e.g. "第9周_软件编程实现").
        """
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise RuntimeError(
                "playwright is not installed. Install it with:\n"
                "  pip install playwright && playwright install chromium"
            )

        out = ensure_dir(output_dir)
        saved_paths: list[str] = []
        doc_name = "unknown"

        logger.info("Launching browser (headless=%s) ...", self._headless)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=self._headless)
            context = browser.new_context(
                viewport={
                    "width": self._viewport_width,
                    "height": self._viewport_height,
                },
            )

            self._inject_cookies(context, cookie_str)
            page = context.new_page()

            # Navigate ---------------------------------------------------------
            logger.info("Navigating to %s", page_url)
            page.goto(page_url, wait_until="domcontentloaded", timeout=60_000)

            # Wait for SPA to render ------------------------------------------
            self._wait_for_spa(page)

            # Click confirmation button if present -----------------------------
            self._click_confirmation(page)

            # Extract document name from the page ------------------------------
            doc_name = self._extract_doc_name(page)
            logger.info("Document name: %s", doc_name)

            # Wait for OW365 iframe -------------------------------------------
            iframe_loc = self._wait_for_ow365_iframe(page)
            if iframe_loc is None:
                logger.error("OW365 iframe not found. Taking full-page fallback.")
                fallback = str(out / "page_001.png")
                page.screenshot(path=fallback, full_page=True)
                saved_paths.append(fallback)
                browser.close()
                return saved_paths, doc_name

            # Detect total slides ----------------------------------------------
            total = self._get_total_slides(page, iframe_loc)
            logger.info("Detected %d slides. Starting capture ...", total)

            # Find the slide SVG element inside the iframe ---------------------
            slide_el = self._find_slide_element(iframe_loc)
            if slide_el is None:
                logger.warning("Could not find slide SVG element. Using iframe as fallback.")
                slide_el = iframe_loc.locator("body")

            # Capture each slide -----------------------------------------------
            for idx in range(1, total + 1):
                page.wait_for_timeout(self._wait_ms)

                filename = f"page_{idx:03d}.png"
                filepath = str(out / filename)

                try:
                    slide_el.screenshot(path=filepath)
                except Exception as exc:
                    logger.debug("Slide screenshot failed for page %d: %s", idx, exc)
                    try:
                        iframe_el = page.locator("iframe[src*='ow365']").first
                        iframe_el.screenshot(path=filepath)
                    except Exception:
                        page.screenshot(path=filepath, full_page=True)

                saved_paths.append(filepath)
                logger.debug("Saved %s", filepath)

                if idx < total:
                    self._click_next(iframe_loc, page)

            browser.close()

        logger.info("Rendered %d slides to %s", len(saved_paths), out)
        return saved_paths, doc_name

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _wait_for_spa(self, page: Any, timeout: int = 30_000) -> None:
        """Wait for the Xiaoya SPA to finish loading."""
        try:
            page.wait_for_function(
                "document.querySelector('#root')?.children?.length > 0",
                timeout=timeout,
            )
            logger.debug("SPA loaded.")
        except Exception:
            logger.warning("SPA load timeout after %dms.", timeout)
        page.wait_for_timeout(2000)

    def _click_confirmation(self, page: Any) -> None:
        """Click the '确定' confirmation button if it appears."""
        try:
            btn = page.locator("button:has-text('确定')")
            if btn.count() > 0 and btn.first.is_visible(timeout=3000):
                logger.info("Clicking confirmation button...")
                btn.first.click()
                page.wait_for_timeout(5000)
        except Exception:
            logger.debug("No confirmation button found.")

    @staticmethod
    def _extract_doc_name(page: Any) -> str:
        """Extract the document name from the page.

        Tries multiple strategies:
        1. Parse from the breadcrumb (e.g. "第9周_软件编程实现.pptx")
        2. Parse from the page title
        3. Parse from the OW365 iframe title
        Falls back to "unknown" if nothing matches.
        """
        import re

        # Strategy 1: breadcrumb — the last segment before ".pptx/.pdf"
        try:
            breadcrumb = page.locator(
                "[class*='breadcrumb'], [class*='Breadcrumb'], [class*='path']"
            )
            if breadcrumb.count() > 0:
                text = breadcrumb.first.inner_text(timeout=3000)
                # Look for filename pattern
                m = re.search(r'([^/\\:*?"<>|]+\.(?:pptx|pdf|docx|doc|xls|xlsx))', text, re.I)
                if m:
                    name = m.group(1)
                    # Remove extension for cleaner naming
                    return re.sub(r'\.[^.]+$', '', name)
        except Exception:
            pass

        # Strategy 2: page title (format: "文件名.pptx | 南开大学小雅")
        try:
            title = page.title()
            m = re.search(r'([^/\\:*?"<>|]+)\.(?:pptx|pdf|docx|doc|xls|xlsx)', title, re.I)
            if m:
                return m.group(1)
        except Exception:
            pass

        # Strategy 3: look for the filename text on the page
        try:
            body_text = page.inner_text("body")
            m = re.search(
                r'([一-鿿\w\s_-]+\.(?:pptx|pdf|docx|doc|xls|xlsx))',
                body_text,
            )
            if m:
                return re.sub(r'\.[^.]+$', '', m.group(1))
        except Exception:
            pass

        return "unknown"

    def _wait_for_ow365_iframe(self, page: Any, timeout: int = 30_000) -> Any | None:
        """Wait for the OW365 iframe to appear and return a frame_locator."""
        try:
            page.wait_for_selector("iframe[src*='ow365']", timeout=timeout)
            logger.info("OW365 iframe detected.")
            page.wait_for_timeout(5000)  # Let iframe content render
            return page.frame_locator("iframe[src*='ow365']")
        except Exception:
            # Try any iframe as fallback
            try:
                page.wait_for_selector("iframe", timeout=5000)
                logger.warning("Using generic iframe fallback.")
                return page.frame_locator("iframe").first
            except Exception:
                return None

    def _get_total_slides(self, page: Any, iframe_loc: Any) -> int:
        """Parse total slide count from the OW365 viewer navigation bar.

        Looks for text like "第 X 张幻灯片，共 N 张" inside the iframe.
        Falls back to checking the parent page.
        """
        # Try inside the iframe first
        for _ in range(3):
            try:
                body_text = iframe_loc.locator("body").inner_text(timeout=5000)
                m = _SLIDE_INFO_PATTERN.search(body_text)
                if m:
                    total = int(m.group(1))
                    logger.debug("Total slides from iframe text: %d", total)
                    return total
            except Exception:
                pass
            page.wait_for_timeout(2000)

        # Fallback: check the parent page text
        try:
            body_text = page.inner_text("body")
            m = _SLIDE_INFO_PATTERN.search(body_text)
            if m:
                total = int(m.group(1))
                logger.debug("Total slides from page text: %d", total)
                return total
        except Exception:
            pass

        # Try to extract from the OW365 page source (NumElementsInSlideList)
        try:
            for frame in page.frames:
                if "ow365" in frame.url:
                    content = frame.content()
                    m = re.search(r"NumElementsInSlideList:(\d+)", content)
                    if m:
                        total = int(m.group(1))
                        logger.debug("Total slides from OW365 metadata: %d", total)
                        return total
        except Exception:
            pass

        logger.warning("Could not detect slide count. Defaulting to 1.")
        return 1

    def _find_slide_element(self, iframe_loc: Any) -> Any | None:
        """Find the slide SVG/image element inside the OW365 iframe.

        OW365 renders slides as SVG elements. We look for the largest
        SVG or the one with an id containing 'slide'.
        """
        # Try specific selectors in order
        selectors = [
            "[id*='slide'] svg",
            "[id*='Slide'] svg",
            "svg[id*='slide']",
            "svg[id*='Slide']",
            "[class*='slide'] svg",
            "[class*='Slide'] svg",
        ]
        for sel in selectors:
            try:
                loc = iframe_loc.locator(sel)
                if loc.count() > 0:
                    el = loc.first
                    box = el.bounding_box()
                    if box and box["width"] > 300 and box["height"] > 200:
                        logger.debug("Found slide SVG: %s (%dx%d)", sel, box["width"], box["height"])
                        return el
            except Exception:
                continue

        # Fallback: find the largest SVG on the page
        try:
            svgs = iframe_loc.locator("svg")
            count = svgs.count()
            best_el = None
            best_area = 0
            for i in range(min(count, 10)):
                try:
                    el = svgs.nth(i)
                    box = el.bounding_box()
                    if box:
                        area = box["width"] * box["height"]
                        if area > best_area and box["width"] > 300:
                            best_area = area
                            best_el = el
                except Exception:
                    continue
            if best_el:
                logger.debug("Found largest SVG element (area=%d)", best_area)
                return best_el
        except Exception:
            pass

        return None

    def _click_next(self, iframe_loc: Any, page: Any) -> None:
        """Advance to the next slide.

        Tries clicking navigation buttons inside the iframe, then
        falls back to keyboard arrow keys.
        """
        # Try clicking next button inside the iframe
        next_selectors = [
            "[class*='next']",
            "[class*='Next']",
            "[aria-label*='next']",
            "[aria-label*='Next']",
            "button[class*='right']",
        ]
        for sel in next_selectors:
            try:
                btn = iframe_loc.locator(sel)
                if btn.count() > 0 and btn.first.is_visible(timeout=500):
                    btn.first.click()
                    logger.debug("Clicked next button: %s", sel)
                    return
            except Exception:
                continue

        # Fallback: use keyboard navigation on the parent page
        logger.debug("Using ArrowRight key for navigation.")
        page.keyboard.press("ArrowRight")

    @staticmethod
    def _inject_cookies(context: Any, cookie_str: str) -> None:
        """Parse a raw Cookie header string and add cookies to context."""
        if not cookie_str or not cookie_str.strip():
            logger.warning("Empty cookie string; no cookies injected.")
            return

        domain = "nankai.ai-augmented.com"
        cookies: list[dict[str, str]] = []

        for pair in cookie_str.split(";"):
            pair = pair.strip()
            if not pair or "=" not in pair:
                continue
            name, _, value = pair.partition("=")
            cookies.append({
                "name": name.strip(),
                "value": value.strip(),
                "domain": domain,
                "path": "/",
            })

        if cookies:
            context.add_cookies(cookies)
            logger.info("Injected %d cookies for domain %s", len(cookies), domain)
        else:
            logger.warning("Cookie string was non-empty but no valid pairs found.")
