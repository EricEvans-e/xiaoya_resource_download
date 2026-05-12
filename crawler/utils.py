"""General-purpose utility functions for the Xiaoya crawler."""

from __future__ import annotations

import functools
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Callable, TypeVar

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])


def ensure_dir(path: str | Path) -> Path:
    """Create the directory (and parents) if it does not already exist.

    Returns the resolved :class:`Path`.
    """
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_filename(name: str, max_length: int = 200) -> str:
    """Remove characters that are illegal in Windows/Linux filenames.

    Parameters
    ----------
    name:
        The original file or directory name.
    max_length:
        Truncate the result to this many characters (default 200, leaving
        room for extensions and paths).

    Returns
    -------
    str
        A safe filename string.
    """
    cleaned = _INVALID_CHARS.sub("_", name).strip(". ")
    if not cleaned:
        cleaned = "untitled"
    return cleaned[:max_length]


def format_size(size_bytes: int | float) -> str:
    """Return a human-readable representation of *size_bytes*.

    Examples
    --------
    >>> format_size(0)
    '0 B'
    >>> format_size(1536)
    '1.50 KB'
    """
    if size_bytes < 0:
        raise ValueError("size_bytes must be non-negative")
    units = ["B", "KB", "MB", "GB", "TB"]
    unit_index = 0
    size = float(size_bytes)
    while size >= 1024.0 and unit_index < len(units) - 1:
        size /= 1024.0
        unit_index += 1
    if unit_index == 0:
        return f"{int(size)} B"
    return f"{size:.2f} {units[unit_index]}"


def retry_decorator(
    max_retries: int = 3,
    delay: float = 1.0,
    backoff: float = 2.0,
    exceptions: tuple[type[BaseException], ...] = (Exception,),
) -> Callable[[F], F]:
    """Decorator that retries a function on failure with exponential backoff.

    Parameters
    ----------
    max_retries:
        Maximum number of retry attempts (default 3).
    delay:
        Initial delay in seconds between retries (default 1).
    backoff:
        Multiplier applied to *delay* after each retry (default 2).
    exceptions:
        Tuple of exception types to catch.  Defaults to ``(Exception,)``.
    """

    def decorator(func: F) -> F:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            current_delay = delay
            last_exc: BaseException | None = None
            for attempt in range(1, max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as exc:
                    last_exc = exc
                    if attempt == max_retries:
                        logger.error(
                            "%s failed after %d attempts: %s",
                            func.__name__,
                            max_retries,
                            exc,
                        )
                        raise
                    logger.warning(
                        "%s attempt %d/%d failed (%s). Retrying in %.1fs…",
                        func.__name__,
                        attempt,
                        max_retries,
                        exc,
                        current_delay,
                    )
                    time.sleep(current_delay)
                    current_delay *= backoff
            # Should be unreachable, but keeps mypy happy
            raise RuntimeError(f"{func.__name__} exhausted retries") from last_exc  # pragma: no cover

        return wrapper  # type: ignore[return-value]

    return decorator
