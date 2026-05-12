"""File downloader with concurrency and progress reporting."""

from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import requests

from .utils import ensure_dir, format_size, retry_decorator, sanitize_filename

logger = logging.getLogger(__name__)


class DocumentDownloader:
    """Download documents from the Xiaoya platform.

    Uses a pre-authenticated :class:`requests.Session` and supports
    streaming downloads with progress logging, automatic retries with
    exponential back-off, and concurrent batch downloads via a thread
    pool.
    """

    def __init__(self, session: requests.Session, config: dict[str, Any]) -> None:
        """Initialise the downloader.

        Parameters
        ----------
        session:
            A :class:`requests.Session` whose auth cookies are already set.
        config:
            The full config dict.  Relevant keys::

                config["download"]["retry"]       – max retries (default 3)
                config["download"]["timeout"]      – HTTP timeout in seconds (default 60)
                config["download"]["concurrency"]  – thread-pool size (default 4)
        """
        self.session = session
        download_cfg: dict[str, Any] = config.get("download", {})
        self.retry_count: int = int(download_cfg.get("retry", 3))
        self.timeout: int = int(download_cfg.get("timeout", 60))
        self.concurrency: int = int(download_cfg.get("concurrency", 4))

    # ------------------------------------------------------------------
    # Public helpers
    # ------------------------------------------------------------------

    def download_file(self, url: str, output_path: str) -> str:
        """Download a single file from a signed URL to a local path.

        The file is first written to ``<output_path>.tmp`` and atomically
        renamed on success so that interrupted downloads never leave a
        half-written file at the final path.

        Parameters
        ----------
        url:
            A (pre-signed) download URL.
        output_path:
            Destination file path.  Parent directories are created
            automatically.

        Returns
        -------
        str
            The *output_path* on success.

        Raises
        ------
        requests.HTTPError
            If the server returns a non-200 status code.
        requests.RequestException
            On network errors after all retries are exhausted.
        """
        output_path = str(output_path)
        ensure_dir(os.path.dirname(output_path) or ".")
        tmp_path = output_path + ".tmp"

        @retry_decorator(
            max_retries=self.retry_count,
            delay=1.0,
            backoff=2.0,
            exceptions=(requests.RequestException,),
        )
        def _do_download() -> str:
            logger.info("Downloading %s -> %s", url, output_path)

            resp = self.session.get(url, stream=True, timeout=self.timeout)
            if resp.status_code != 200:
                raise requests.HTTPError(
                    f"HTTP {resp.status_code} for {url}",
                    response=resp,
                )

            total_size = int(resp.headers.get("content-length", 0))
            downloaded = 0
            last_log_bytes = 0
            last_log_pct = -1
            ten_mb = 10 * 1024 * 1024
            base_name = os.path.basename(output_path)

            with open(tmp_path, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=8192):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    downloaded += len(chunk)

                    # Log every 10 % when size is known, else every 10 MB.
                    if total_size > 0:
                        pct = downloaded * 100 // total_size
                        if pct // 10 > last_log_pct // 10:
                            logger.info(
                                "Progress %s: %d%% (%s / %s)",
                                base_name,
                                pct,
                                format_size(downloaded),
                                format_size(total_size),
                            )
                            last_log_pct = pct
                    else:
                        if downloaded - last_log_bytes >= ten_mb:
                            logger.info(
                                "Progress %s: %s downloaded",
                                base_name,
                                format_size(downloaded),
                            )
                            last_log_bytes = downloaded

            # Atomic rename: tmp -> final.
            if os.path.exists(output_path):
                os.remove(output_path)
            os.rename(tmp_path, output_path)
            logger.info(
                "Completed %s (%s)",
                base_name,
                format_size(downloaded),
            )
            return output_path

        try:
            return _do_download()
        except Exception:
            # Clean up partial tmp file on final failure.
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise

    def download_batch(
        self,
        tasks: list[dict[str, str]],
        output_dir: str,
    ) -> dict[str, list]:
        """Download multiple files concurrently.

        Parameters
        ----------
        tasks:
            List of task dicts, each with keys ``"url"``, ``"filename"``,
            and ``"name"``.
        output_dir:
            Directory in which to save downloaded files.

        Returns
        -------
        dict
            ``{"success": [saved paths], "failed": [{"name": ..., "error": ...}]}``
        """
        ensure_dir(output_dir)
        success: list[str] = []
        failed: list[dict[str, str]] = []
        total = len(tasks)

        if total == 0:
            logger.info("No download tasks provided.")
            return {"success": success, "failed": failed}

        logger.info(
            "Starting batch download: %d file(s), concurrency=%d",
            total,
            self.concurrency,
        )

        def _process(task: dict[str, str]) -> tuple[str | None, dict[str, str] | None]:
            name = task.get("name", "unknown")
            filename = sanitize_filename(task.get("filename", name))
            dest = str(Path(output_dir) / filename)
            try:
                path = self.download_file(task["url"], dest)
                return path, None
            except Exception as exc:  # noqa: BLE001
                logger.error("Failed to download '%s': %s", name, exc)
                return None, {"name": name, "error": str(exc)}

        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            future_map = {pool.submit(_process, t): t for t in tasks}
            completed = 0

            for future in as_completed(future_map):
                completed += 1
                path, error = future.result()
                if path is not None:
                    success.append(path)
                if error is not None:
                    failed.append(error)
                logger.info(
                    "Batch progress: %d / %d (%d ok, %d failed)",
                    completed,
                    total,
                    len(success),
                    len(failed),
                )

        logger.info(
            "Batch download finished: %d succeeded, %d failed out of %d",
            len(success),
            len(failed),
            total,
        )
        return {"success": success, "failed": failed}
