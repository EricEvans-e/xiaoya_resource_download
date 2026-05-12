"""CLI entry point for the Xiaoya crawler.

Ties together authentication, API access, downloading, browser rendering,
and PDF conversion into a single coherent pipeline controlled via CLI
arguments and a JSON configuration file.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path
from typing import Any

from .api import XiaoyaAPI
from .auth import AuthManager
from .config import BASE_URL, load_config
from .converter import DocumentConverter
from .downloader import DocumentDownloader
from .renderer import PageRenderer
from .utils import ensure_dir, sanitize_filename

logger = logging.getLogger(__name__)


# ── CLI argument parsing ───────────────────────────────────────────────

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments.

    Parameters
    ----------
    argv:
        Argument list to parse.  ``None`` reads from ``sys.argv[1:]``.

    Returns
    -------
    argparse.Namespace
        The parsed arguments.
    """
    parser = argparse.ArgumentParser(
        prog="xiaoya-crawler",
        description=(
            "Download documents from the Nankai Xiaoya online-education "
            "platform.  Supports direct API download and browser-screenshot "
            "fallback."
        ),
    )
    parser.add_argument(
        "-c", "--config",
        default="config.json",
        help="Path to JSON config file (default: config.json)",
    )
    parser.add_argument(
        "-m", "--method",
        choices=["auto", "api", "browser"],
        help="Override download method: auto, api, or browser",
    )
    parser.add_argument(
        "-o", "--output",
        help="Override the output directory",
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    parser.add_argument(
        "--doc",
        metavar="NAME",
        help="Only download documents whose name contains NAME (partial match)",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        dest="list_only",
        help="List available resources without downloading",
    )
    return parser.parse_args(argv)


# ── Logging setup ──────────────────────────────────────────────────────

def setup_logging(verbose: bool = False) -> None:
    """Configure the root logger.

    Parameters
    ----------
    verbose:
        When *True*, set the log level to ``DEBUG``; otherwise ``INFO``.
    """
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


# ── Config overrides ──────────────────────────────────────────────────

def apply_overrides(config: dict[str, Any], args: argparse.Namespace) -> None:
    """Apply CLI overrides to the loaded configuration dictionary.

    Parameters
    ----------
    config:
        Mutable configuration dictionary (modified in place).
    args:
        Parsed CLI arguments.
    """
    if args.method:
        config["method"] = args.method
    if args.output:
        config["output_dir"] = args.output


# ── Output helpers ─────────────────────────────────────────────────────

def print_resources_table(resources: list[dict[str, Any]]) -> None:
    """Print a formatted table of available course resources.

    Parameters
    ----------
    resources:
        List of resource dictionaries as returned by
        :meth:`XiaoyaAPI.get_course_resources`.
    """
    if not resources:
        print("No resources found.")
        return

    # Determine column widths
    headers = ("#", "Name", "Type", "Source")
    rows: list[tuple[str, str, str, str]] = []
    for idx, res in enumerate(resources, 1):
        name = res.get("name", "unknown")
        rtype = res.get("type", _guess_type(name))
        source = res.get("ossKey") or res.get("url") or res.get("pageUrl") or "-"
        # Truncate long source strings for display
        if len(str(source)) > 60:
            source = str(source)[:57] + "..."
        rows.append((str(idx), name, rtype, source))

    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    # Cap name column width to keep the table readable
    widths[1] = min(widths[1], 50)

    def _fmt_row(cells: tuple[str, ...]) -> str:
        parts: list[str] = []
        for i, cell in enumerate(cells):
            parts.append(cell.ljust(widths[i]))
        return "  ".join(parts)

    separator = "  ".join("-" * w for w in widths)
    print(_fmt_row(headers))
    print(separator)
    for row in rows:
        # Re-truncate the name column for consistent output
        display_row = (
            row[0],
            row[1][: widths[1]],
            row[2],
            row[3],
        )
        print(_fmt_row(display_row))

    print(separator)
    print(f"Total: {len(resources)} resource(s)")


def _guess_type(filename: str) -> str:
    """Infer a document type from the filename extension."""
    lower = filename.lower()
    for ext in ("pdf", "pptx", "ppt", "docx", "doc", "xlsx", "xls"):
        if lower.endswith(f".{ext}"):
            return ext
    return "unknown"


def print_report(results: dict[str, list]) -> None:
    """Print a summary report of the download session.

    Parameters
    ----------
    results:
        Dictionary with keys ``"success"``, ``"failed"``, and ``"skipped"``,
        each mapping to a list.
    """
    success: list[str] = results.get("success", [])
    failed: list[dict[str, Any]] = results.get("failed", [])
    skipped: list[dict[str, Any]] = results.get("skipped", [])

    print()
    print("=" * 60)
    print("  DOWNLOAD REPORT")
    print("=" * 60)
    print(f"  Successful : {len(success)}")
    print(f"  Failed     : {len(failed)}")
    print(f"  Skipped    : {len(skipped)}")
    print(f"  Total      : {len(success) + len(failed) + len(skipped)}")
    print("=" * 60)

    if success:
        print()
        print("Successful downloads:")
        for path in success:
            print(f"  [OK] {path}")

    if failed:
        print()
        print("Failed downloads:")
        for item in failed:
            name = item.get("name", "unknown")
            err = item.get("error", "unknown error")
            print(f"  [FAIL] {name}: {err}")

    if skipped:
        print()
        print("Skipped:")
        for item in skipped:
            name = item.get("name", "unknown")
            reason = item.get("reason", "unknown reason")
            print(f"  [SKIP] {name}: {reason}")

    print()


# ── URL resolution helper ──────────────────────────────────────────────

def _resolve_signed_url(api: XiaoyaAPI, resource: dict[str, Any]) -> str | None:
    """Try to obtain a signed download URL for a resource.

    Resolution order:
    1. If ``ossKey`` is present and looks like a bare key (not ``http``),
       call :meth:`XiaoyaAPI.get_signed_url_from_key`.
    2. If ``ossKey`` is a full URL, call :meth:`XiaoyaAPI.get_signed_url`.
    3. If ``url`` is present, treat it similarly.
    4. Fall back to :meth:`XiaoyaAPI.get_signed_url` with whatever we have.

    Returns ``None`` if no URL could be resolved.
    """
    candidates: list[str] = []
    oss_key = resource.get("ossKey", "")
    url = resource.get("url", "")

    if oss_key:
        candidates.append(oss_key)
    if url and url != oss_key:
        candidates.append(url)

    for candidate in candidates:
        if not candidate:
            continue
        if candidate.startswith("http"):
            # Could be a full OSS URL — try signing it directly
            signed = api.get_signed_url(candidate)
            if signed:
                return signed
        else:
            # Looks like a bare OSS key — prefix with the OSS base
            signed = api.get_signed_url_from_key(candidate)
            if signed:
                return signed

    return None


# ── Main pipeline ──────────────────────────────────────────────────────

def main(argv: list[str] | None = None) -> int:
    """Run the Xiaoya document-crawler pipeline.

    Parameters
    ----------
    argv:
        CLI arguments (defaults to ``sys.argv[1:]``).

    Returns
    -------
    int
        Exit code: 0 on full success, 1 if any download failed.
    """
    args = parse_args(argv)
    setup_logging(args.verbose)

    # 1. Load and merge configuration
    config: dict[str, Any] = load_config(args.config)
    apply_overrides(config, args)
    logger.info(
        "Configuration loaded — method=%s, output_dir=%s",
        config["method"],
        config["output_dir"],
    )

    # 2. Authenticate
    auth = AuthManager(config=config)
    session = auth.get_session()

    if not auth.validate():
        logger.error(
            "Cookie expired or invalid.  Please obtain a fresh cookie from "
            "your browser and update the config."
        )
        print("Cookie expired! Get a new cookie from browser.")
        return 1

    logger.info("Authentication successful.")

    # 3. Fetch course resources
    course_url: str = config.get("course_url", "")
    if not course_url:
        logger.error("No course_url configured.  Please set it in config.json.")
        print("Error: course_url is not set in the configuration.")
        return 1

    api = XiaoyaAPI(session)
    resources = api.get_course_resources(course_url)
    logger.info("Found %d resource(s) for the course.", len(resources))

    # 4. --list mode: display resources and exit
    if args.list_only:
        print_resources_table(resources)
        return 0

    # 5. Optional name filter
    if args.doc:
        before = len(resources)
        keyword = args.doc
        resources = [
            r for r in resources
            if keyword in r.get("name", "")
            or keyword in r.get("resourceId", "")
            or keyword in r.get("documentId", "")
        ]
        logger.info(
            "Filtered by '%s': %d -> %d resource(s).",
            keyword,
            before,
            len(resources),
        )

    if not resources:
        print("No matching resources to download.")
        return 0

    # 6. Prepare helpers
    downloader = DocumentDownloader(session, config)
    renderer = PageRenderer(config)
    converter = DocumentConverter()
    output_root = Path(config["output_dir"])
    method: str = config["method"]

    results: dict[str, list] = {"success": [], "failed": [], "skipped": []}

    total = len(resources)
    logger.info("Starting download of %d resource(s) (method=%s).", total, method)

    for idx, resource in enumerate(resources, 1):
        name: str = resource.get("name", "unknown")
        safe_name = sanitize_filename(name)
        logger.info("[%d/%d] Processing: %s", idx, total, name)

        output_dir = ensure_dir(output_root / safe_name)

        # ── Try API download ───────────────────────────────────────
        if method in ("auto", "api"):
            signed_url = _resolve_signed_url(api, resource)
            if signed_url:
                try:
                    dest = str(output_dir / safe_name)
                    path = downloader.download_file(signed_url, dest)
                    results["success"].append(path)
                    logger.info("[%d/%d] OK (API): %s", idx, total, path)
                    continue
                except Exception as exc:
                    logger.warning(
                        "[%d/%d] API download failed for '%s': %s",
                        idx, total, name, exc,
                    )
                    if method == "api":
                        # Strict API-only mode — do not fall back
                        results["failed"].append(
                            {"name": name, "error": str(exc)}
                        )
                        continue
            else:
                logger.debug(
                    "[%d/%d] No signed URL obtainable for '%s'.",
                    idx, total, name,
                )
                if method == "api":
                    results["failed"].append(
                        {"name": name, "error": "Could not obtain signed URL"}
                    )
                    continue

        # ── Browser fallback ───────────────────────────────────────
        if method in ("auto", "browser"):
            # Construct pageUrl from components if not directly available
            page_url: str = resource.get("pageUrl") or ""
            if not page_url:
                gid = resource.get("groupId", "")
                rid = resource.get("resourceId", "")
                did = resource.get("documentId", "")
                if gid and rid and did:
                    page_url = f"{BASE_URL}/app/jx-web/mycourse/{gid}/resource/{rid}/{did}"
                else:
                    page_url = resource.get("url") or resource.get("ossKey") or ""
            if page_url:
                try:
                    cookie_str: str = config.get("cookie", "")
                    images, doc_name = renderer.render_document(
                        page_url, str(output_dir), cookie_str
                    )
                    if images:
                        # Use the name extracted from the page if available
                        pdf_name = sanitize_filename(doc_name) if doc_name != "unknown" else safe_name
                        pdf_path = str(output_dir / f"{pdf_name}.pdf")
                        converter.images_to_pdf(images, pdf_path)
                        results["success"].append(pdf_path)
                        logger.info(
                            "[%d/%d] OK (browser -> PDF): %s",
                            idx, total, pdf_path,
                        )
                    else:
                        results["failed"].append(
                            {"name": name, "error": "No pages captured"}
                        )
                except Exception as exc:
                    logger.error(
                        "[%d/%d] Browser rendering failed for '%s': %s",
                        idx, total, name, exc,
                    )
                    results["failed"].append(
                        {"name": name, "error": str(exc)}
                    )
            else:
                results["skipped"].append(
                    {"name": name, "reason": "No URL available"}
                )
                logger.info("[%d/%d] Skipped '%s': no URL.", idx, total, name)

    # 7. Print report
    print_report(results)
    return 0 if not results["failed"] else 1


# ── Entry point ────────────────────────────────────────────────────────

if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted by user.")
        sys.exit(130)
