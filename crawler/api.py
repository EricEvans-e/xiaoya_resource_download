"""Xiaoya platform API client."""

from __future__ import annotations

import logging
import re
import uuid

import requests

from .config import BASE_URL, OSS_BASE, SEE_SIGN_URL_PATH

logger = logging.getLogger(__name__)


class XiaoyaAPI:
    """Low-level API wrapper for the Xiaoya platform.

    Parameters
    ----------
    session:
        A :class:`requests.Session` with authentication cookies already set.
    """

    def __init__(self, session: requests.Session) -> None:
        self._session = session

    # ------------------------------------------------------------------
    # Course resources
    # ------------------------------------------------------------------

    def get_course_resources(self, course_url: str) -> list[dict]:
        """Fetch the resource list for a course.

        Tries multiple strategies:
        1. Parse the course URL for direct resource IDs
        2. Query known API endpoints with the group ID
        3. Parse the rendered HTML for resource links

        Parameters
        ----------
        course_url:
            Full course page URL, e.g.
            ``https://nankai.ai-augmented.com/app/jx-web/mycourse/{gid}/resource/{rid}/{did}``
            or ``https://nankai.ai-augmented.com/group/home?gid=xxx``

        Returns
        -------
        list[dict]
            Each dict contains keys like ``name``, ``url``, ``pageUrl``,
            ``type``, ``ossKey``, ``resourceId``, ``documentId``.
        """
        resources: list[dict] = []

        # Strategy 0: If the URL itself points to a single document, extract it
        doc_info = self._parse_doc_url(course_url)
        if doc_info:
            resources.append(doc_info)
            logger.info("Extracted single document from URL: %s", doc_info.get("name"))
            return resources

        # Extract group ID from URL
        gid = self._extract_gid(course_url)
        if not gid:
            logger.error("Could not extract group ID from %s", course_url)
            return self._parse_resources_from_html(course_url)

        # Add x-lrs-domain header for API calls
        original_domain = self._session.headers.get("x-lrs-domain", "")
        self._session.headers["x-lrs-domain"] = f"course&{gid}&&"

        # Strategy 1: Try known API endpoints
        endpoints = [
            f"/api/jw-starcmooc/group/{gid}/resource/list",
            f"/api/jw-starcmooc/resource/list?gid={gid}",
            f"/api/jw-starcmooc/group/{gid}/resources",
            f"/api/jw-starcmooc/v2/group/{gid}/resource/tree",
            f"/api/jw-starcmooc/v2/group/{gid}/resources",
        ]

        for endpoint in endpoints:
            resources = self._try_api_endpoint(endpoint)
            if resources:
                break

        # Restore original header
        if original_domain:
            self._session.headers["x-lrs-domain"] = original_domain
        elif "x-lrs-domain" in self._session.headers:
            del self._session.headers["x-lrs-domain"]

        # Strategy 2: Parse HTML if API failed
        if not resources:
            resources = self._parse_resources_from_html(course_url)

        logger.info("Found %d resources total", len(resources))
        return resources

    def _try_api_endpoint(self, endpoint: str) -> list[dict]:
        """Try fetching resources from an API endpoint."""
        url = BASE_URL + endpoint
        try:
            resp = self._session.get(url, timeout=15)
            if resp.status_code != 200:
                return []
            data = resp.json()

            # Handle different response shapes
            resources = data.get("data", data)
            if isinstance(resources, list):
                logger.info("Found %d resources via %s", len(resources), endpoint)
                return self._normalize_resources(resources)
            if isinstance(resources, dict):
                for key in ("list", "items", "children", "resources"):
                    if key in resources and isinstance(resources[key], list):
                        logger.info("Found %d resources via %s", len(resources[key]), endpoint)
                        return self._normalize_resources(resources[key])
        except Exception as exc:
            logger.debug("Endpoint %s failed: %s", endpoint, exc)
        return []

    @staticmethod
    def _normalize_resources(raw: list) -> list[dict]:
        """Normalize resource dicts to a consistent shape."""
        result = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            res = {
                "name": item.get("name") or item.get("title") or item.get("fileName", "unknown"),
                "type": item.get("type") or item.get("fileType", ""),
                "resourceId": item.get("resourceId") or item.get("id", ""),
                "documentId": item.get("documentId") or item.get("docId", ""),
                "ossKey": item.get("ossKey") or item.get("ossKey", ""),
                "url": item.get("url") or item.get("fileUrl") or item.get("downloadUrl", ""),
                "pageUrl": item.get("pageUrl") or item.get("previewUrl", ""),
            }
            result.append(res)
        return result

    @staticmethod
    def _parse_doc_url(url: str) -> dict | None:
        """Extract document info from a direct document URL.

        URL pattern:
        /app/jx-web/mycourse/{groupId}/resource/{resourceId}/{documentId}
        """
        match = re.search(
            r"/mycourse/(\d+)/resource/(\d+)/(\d+)",
            url,
        )
        if not match:
            return None
        gid, rid, did = match.group(1), match.group(2), match.group(3)
        # Try to extract filename from URL or page title
        name_match = re.search(r"/([^/]+\.(?:pdf|pptx|docx|doc|xls|xlsx))", url, re.I)
        name = name_match.group(1) if name_match else f"document_{did}"
        return {
            "name": name,
            "groupId": gid,
            "resourceId": rid,
            "documentId": did,
            "pageUrl": url,
            "type": name.rsplit(".", 1)[-1].lower() if "." in name else "",
        }

    @staticmethod
    def _extract_gid(url: str) -> str | None:
        """Extract the group/course ID from a Xiaoya URL."""
        # Pattern 1: /mycourse/{gid}/resource/...
        match = re.search(r"/mycourse/(\d+)", url)
        if match:
            return match.group(1)
        # Pattern 2: ?gid=xxx
        match = re.search(r"[?&]gid=([^&]+)", url)
        return match.group(1) if match else None

    def _parse_resources_from_html(self, course_url: str) -> list[dict]:
        """Fallback: parse the course page HTML for resource links."""
        try:
            resp = self._session.get(course_url, timeout=15)
            resp.raise_for_status()
        except Exception as exc:
            logger.error("Failed to fetch course page: %s", exc)
            return []

        resources: list[dict] = []
        seen: set[str] = set()

        # Pattern 1: Full URLs to documents on OSS
        for match in re.finditer(
            r'(https?://[^"\'<>\s]*\.(?:pdf|pptx|docx|doc|xls|xlsx))[^"\'<>\s]*',
            resp.text,
            re.I,
        ):
            val = match.group(1)
            if val not in seen:
                seen.add(val)
                resources.append({"name": val.rsplit("/", 1)[-1], "url": val})

        # Pattern 2: SPA route links to documents
        for match in re.finditer(
            r'/app/jx-web/mycourse/(\d+)/resource/(\d+)/(\d+)',
            resp.text,
        ):
            gid, rid, did = match.group(1), match.group(2), match.group(3)
            key = f"{gid}/{rid}/{did}"
            if key not in seen:
                seen.add(key)
                page_url = f"{BASE_URL}/app/jx-web/mycourse/{gid}/resource/{rid}/{did}"
                resources.append({
                    "name": f"document_{did}",
                    "groupId": gid,
                    "resourceId": rid,
                    "documentId": did,
                    "pageUrl": page_url,
                })

        logger.info("Parsed %d resource links from HTML", len(resources))
        return resources

    # ------------------------------------------------------------------
    # Signed URLs
    # ------------------------------------------------------------------

    def get_signed_url(self, oss_url: str) -> str | None:
        """Request a time-limited signed URL for an OSS object.

        Endpoint: GET /api/jw-starcmooc/oss/seeSignUrl?url={oss_url}

        Parameters
        ----------
        oss_url:
            The full OSS object URL, e.g.
            ``https://aia-publication.oss-cn-shanghai.aliyuncs.com/path/file.pdf``

        Returns
        -------
        str or None
            The signed URL, or *None* on failure.
        """
        endpoint = BASE_URL + SEE_SIGN_URL_PATH
        try:
            resp = self._session.get(
                endpoint,
                params={"url": oss_url},
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()

            # Try common response shapes
            if isinstance(data, dict):
                inner = data.get("data", data)
                if isinstance(inner, str) and inner.startswith("http"):
                    return inner
                if isinstance(inner, dict):
                    for key in ("signUrl", "url", "signedUrl", "downloadUrl"):
                        if key in inner and inner[key]:
                            return inner[key]
            elif isinstance(data, str) and data.startswith("http"):
                return data

            logger.warning("Unexpected signUrl response: %s", data)
            return None
        except Exception as exc:
            logger.error("Failed to get signed URL for %s: %s", oss_url, exc)
            return None

    def get_signed_url_from_key(self, oss_key: str) -> str | None:
        """Build full OSS URL from a key, then sign it."""
        full_url = f"{OSS_BASE}/{oss_key.lstrip('/')}"
        return self.get_signed_url(full_url)
