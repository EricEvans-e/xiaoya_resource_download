"""Cookie-based authentication for the Xiaoya platform."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path

import requests

from .config import BASE_URL, load_config

logger = logging.getLogger(__name__)

# Realistic browser headers — matches the real Chrome 146 request observed
_DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/146.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Referer": BASE_URL + "/",
    "sec-ch-ua": '"Chromium";v="146", "Not-A.Brand";v="24", "Google Chrome";v="146"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "x-lrs-application": f"{BASE_URL}&V2.2.4600",
    "x-lrs-device": "Web&Chrome&Windows",
}


def _extract_token(cookie_str: str) -> str | None:
    """Extract the ``NK-prd-access-token`` value from a cookie string."""
    for pair in cookie_str.split(";"):
        pair = pair.strip()
        if pair.startswith("NK-prd-access-token="):
            return pair.split("=", 1)[1].strip()
    return None


class AuthManager:
    """Manage cookie-based authentication for the Xiaoya platform.

    Parameters
    ----------
    cookie_str:
        Raw ``key=value`` cookie string (semicolon-separated pairs).
    cookie_file:
        Path to a text file containing the cookie string.  Ignored when
        *cookie_str* is provided.
    config:
        Optional config dict (from :func:`config.load_config`).  Used as a
        fallback source for ``cookie`` and ``course_url``.
    """

    def __init__(
        self,
        cookie_str: str | None = None,
        cookie_file: str | None = None,
        config: dict | None = None,
    ) -> None:
        self._config = config or {}
        self._cookie_str = cookie_str or self._config.get("cookie", "")

        # Fall back to reading from file
        if not self._cookie_str and cookie_file:
            path = Path(cookie_file)
            if path.exists():
                self._cookie_str = path.read_text(encoding="utf-8").strip()

        self._token = _extract_token(self._cookie_str)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_session(self) -> requests.Session:
        """Return a :class:`requests.Session` pre-configured with cookies,
        Bearer token, and browser-like headers."""
        session = requests.Session()
        session.headers.update(_DEFAULT_HEADERS)

        if self._cookie_str:
            session.headers["Cookie"] = self._cookie_str
            # Set cookies properly for the target domain
            for pair in self._cookie_str.split(";"):
                pair = pair.strip()
                if "=" in pair:
                    name, value = pair.split("=", 1)
                    session.cookies.set(name.strip(), value.strip(),
                                        domain="nankai.ai-augmented.com")

        # Set Bearer token from NK-prd-access-token cookie
        if self._token:
            session.headers["Authorization"] = f"Bearer {self._token}"
            session.headers["token"] = self._token

        return session

    def get_token(self) -> str | None:
        """Return the extracted Bearer token, if available."""
        return self._token

    def get_group_id(self) -> str | None:
        """Extract the group/course ID from the config's ``course_url``."""
        course_url = self._config.get("course_url", "")
        # URL pattern: /app/jx-web/mycourse/{groupId}/resource/...
        import re
        match = re.search(r"/mycourse/(\d+)", course_url)
        if match:
            return match.group(1)
        # Fallback: ?gid=xxx
        match = re.search(r"[?&]gid=([^&]+)", course_url)
        return match.group(1) if match else None

    def validate(self, course_url: str | None = None) -> bool:
        """Check whether the stored cookie is still valid.

        Makes a GET request to the course page (or platform homepage) and
        returns ``True`` if the server responds with HTTP 200 **and** does
        *not* redirect to a login page.
        """
        url = (
            course_url
            or self._config.get("course_url")
            or BASE_URL
        )
        session = self.get_session()
        try:
            resp = session.get(url, timeout=15, allow_redirects=False)
            if resp.status_code == 200:
                return True
            if 300 <= resp.status_code < 400:
                location = resp.headers.get("Location", "")
                if "login" in location.lower() or "auth" in location.lower():
                    logger.warning("Cookie expired — redirected to %s", location)
                    return False
                return True
            logger.warning("Unexpected status %d from %s", resp.status_code, url)
            return False
        except requests.RequestException as exc:
            logger.error("Validation request failed: %s", exc)
            return False

    def refresh_cookie(self) -> str:
        """Refresh the authentication cookie (stub)."""
        logger.info("refresh_cookie() is not yet implemented — returning current cookie.")
        return self._cookie_str
