"""Convert page images into a single PDF document."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from PIL import Image

from .utils import ensure_dir

logger = logging.getLogger(__name__)


class DocumentConverter:
    """Convert a sequence of page images into a single PDF file."""

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def images_to_pdf(self, image_paths: list[str], output_path: str) -> str:
        """Merge multiple page images into one PDF file.

        Parameters
        ----------
        image_paths:
            List of image file paths (any order).  Images are sorted by
            filename so that ``page_001.png`` comes before ``page_002.png``.
        output_path:
            Destination path for the resulting PDF.

        Returns
        -------
        str
            The *output_path* that was written to.

        Notes
        -----
        Uses ``img2pdf`` for best quality (preserves original resolution
        without re-encoding pixel data).  Falls back to Pillow if
        ``img2pdf`` is unavailable or raises an error.
        """
        if not image_paths:
            raise ValueError("image_paths must not be empty")

        # Sort by filename so pages appear in the correct order.
        sorted_paths = sorted(image_paths, key=lambda p: Path(p).name)

        # Ensure the output directory exists.
        ensure_dir(Path(output_path).parent)

        logger.info(
            "Converting %d images to PDF: %s", len(sorted_paths), output_path
        )

        # Try img2pdf first (lossless, fastest).
        pdf_bytes: Optional[bytes] = self._try_img2pdf(sorted_paths)
        if pdf_bytes is not None:
            Path(output_path).write_bytes(pdf_bytes)
            logger.info("PDF written via img2pdf: %s", output_path)
            return output_path

        # Fallback: Pillow.
        self._pillow_pdf(sorted_paths, output_path)
        logger.info("PDF written via Pillow fallback: %s", output_path)
        return output_path

    def optimize_image(self, image_path: str, max_width: int = 1920) -> str:
        """Optimize a single page image for PDF embedding.

        Operations performed:
        * Resize to *max_width* if the image is wider (preserving aspect
          ratio).
        * Convert RGBA / palette images to RGB so that every pixel is
          opaque and PDF-compatible.
        * Overwrite the original file with the optimized PNG.

        Parameters
        ----------
        image_path:
            Path to the source image.
        max_width:
            Maximum allowed width in pixels (default 1920).

        Returns
        -------
        str
            The same *image_path*, after in-place optimization.
        """
        path = Path(image_path)
        if not path.is_file():
            raise FileNotFoundError(f"Image not found: {image_path}")

        img = Image.open(path)

        # Convert to RGB (handles RGBA, palette, CMYK, etc.)
        if img.mode != "RGB":
            logger.debug("Converting %s from %s to RGB", path.name, img.mode)
            img = img.convert("RGB")

        # Resize if wider than max_width.
        if img.width > max_width:
            ratio = max_width / img.width
            new_size = (max_width, int(img.height * ratio))
            logger.debug(
                "Resizing %s from %dx%d to %dx%d",
                path.name,
                img.width,
                img.height,
                new_size[0],
                new_size[1],
            )
            img = img.resize(new_size, Image.LANCZOS)

        img.save(path, format="PNG", optimize=True)
        logger.debug("Optimized image saved: %s", image_path)
        return image_path

    def batch_optimize(self, image_dir: str, max_width: int = 1920) -> list[str]:
        """Optimize all PNG images in a directory.

        Parameters
        ----------
        image_dir:
            Directory containing page images.
        max_width:
            Maximum allowed width in pixels (default 1920).

        Returns
        -------
        list[str]
            Sorted list of optimized image paths.
        """
        directory = Path(image_dir)
        if not directory.is_dir():
            raise NotADirectoryError(f"Not a directory: {image_dir}")

        png_files = sorted(directory.glob("*.png"))
        if not png_files:
            logger.warning("No PNG files found in %s", image_dir)
            return []

        logger.info(
            "Batch optimizing %d images in %s (max_width=%d)",
            len(png_files),
            image_dir,
            max_width,
        )

        optimized: list[str] = []
        for img_path in png_files:
            self.optimize_image(str(img_path), max_width=max_width)
            optimized.append(str(img_path))

        logger.info("Batch optimization complete: %d images", len(optimized))
        return optimized

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _try_img2pdf(image_paths: list[str]) -> Optional[bytes]:
        """Attempt lossless conversion with *img2pdf*.

        Returns the raw PDF bytes on success, or ``None`` if the library
        is missing or conversion fails (e.g. unsupported colour space).
        """
        try:
            import img2pdf  # type: ignore[import-untyped]
        except ImportError:
            logger.info(
                "img2pdf not installed; falling back to Pillow for PDF creation"
            )
            return None

        try:
            # img2pdf needs all images to be JPEG/PNG without alpha.
            # Pre-convert any RGBA images to RGB into a temporary buffer.
            cleaned: list[str | bytes] = []
            for p in image_paths:
                img = Image.open(p)
                if img.mode == "RGBA":
                    bg = Image.new("RGB", img.size, (255, 255, 255))
                    bg.paste(img, mask=img.split()[3])
                    import io

                    buf = io.BytesIO()
                    bg.save(buf, format="PNG")
                    cleaned.append(buf.getvalue())
                else:
                    cleaned.append(p)

            pdf_bytes = img2pdf.convert(cleaned)
            return pdf_bytes
        except Exception as exc:
            logger.warning("img2pdf conversion failed (%s); using Pillow", exc)
            return None

    @staticmethod
    def _pillow_pdf(image_paths: list[str], output_path: str) -> None:
        """Create a PDF using only Pillow (re-encodes images)."""
        first, *rest = image_paths
        first_img = Image.open(first)
        rest_imgs = [Image.open(p) for p in rest]

        # Ensure RGB mode for every page.
        def _to_rgb(img: Image.Image) -> Image.Image:
            if img.mode != "RGB":
                return img.convert("RGB")
            return img

        first_rgb = _to_rgb(first_img)
        rest_rgb = [_to_rgb(img) for img in rest_imgs]

        first_rgb.save(
            output_path,
            format="PDF",
            save_all=True,
            append_images=rest_rgb,
            resolution=150.0,
        )

        # Close all handles.
        first_img.close()
        for img in rest_imgs:
            img.close()
