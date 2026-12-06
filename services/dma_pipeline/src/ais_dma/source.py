"""Download and check the DMA archives (never invents a URL: the base is configured)."""

from __future__ import annotations

import hashlib
import os
import tempfile
import zipfile
from datetime import date
from typing import Any

import httpx
from pyarrow import fs

from services.dma_pipeline.src.ais_dma.config import DmaSettings
from services.dma_pipeline.src.ais_dma.io import put_file


class SourceError(RuntimeError):
    """The archive of a day cannot be fetched or is corrupt."""


def make_client() -> httpx.Client:
    """HTTP client with long read timeouts (archives are large) and redirects followed."""
    return httpx.Client(
        timeout=httpx.Timeout(60.0, read=600.0),
        follow_redirects=True,
        headers={"User-Agent": "ais-detecteur-anomalie/1.0"},
    )


def archive_url(settings: DmaSettings, day: date) -> str:
    """URL of the archive of a day.

    Raises:
        SourceError: If DMA_BASE_URL is not set.
    """
    if not settings.base_url:
        raise SourceError("DMA_BASE_URL is not set: verify the listing first (cli verify-source)")
    return f"{settings.base_url.rstrip('/')}/{settings.archive_pattern.format(day=day)}"


def head(client: httpx.Client, url: str) -> dict[str, Any]:
    """HEAD request reporting what the server says about an archive.

    Returns:
        Status code, size, last-modified and content type (None when absent).
    """
    response = client.head(url)
    headers = response.headers
    return {
        "url": url,
        "status": response.status_code,
        "size_bytes": int(headers["content-length"]) if "content-length" in headers else None,
        "last_modified": headers.get("last-modified"),
        "content_type": headers.get("content-type"),
    }


def fetch_archive(
    client: httpx.Client,
    url: str,
    filesystem: fs.FileSystem,
    path: str,
    tmp_dir: str | None = None,
) -> tuple[str, int]:
    """Download an archive, check it, and store the original ZIP unchanged.

    The download goes through a local temporary file so that a broken transfer never reaches
    the store: size against Content-Length and the ZIP CRCs are verified first.

    Args:
        client: HTTP client.
        url: Archive URL.
        filesystem: Target filesystem.
        path: Destination path of the ZIP.
        tmp_dir: Directory of the temporary file.

    Returns:
        The SHA-256 of the archive and its size in bytes.

    Raises:
        SourceError: If the archive is absent, truncated or not a valid ZIP.
    """
    digest = hashlib.sha256()
    written = 0
    with tempfile.NamedTemporaryFile(dir=tmp_dir, suffix=".zip", delete=False) as tmp:
        tmp_path = tmp.name
        try:
            with client.stream("GET", url) as response:
                if response.status_code != 200:
                    raise SourceError(f"{url}: HTTP {response.status_code}")
                expected = response.headers.get("content-length")
                for chunk in response.iter_bytes(1 << 20):
                    tmp.write(chunk)
                    digest.update(chunk)
                    written += len(chunk)
            tmp.flush()
            if expected is not None and int(expected) != written:
                raise SourceError(f"{url}: {written} bytes received, {expected} expected")
            if not zipfile.is_zipfile(tmp_path):
                raise SourceError(f"{url}: not a ZIP archive")
            with zipfile.ZipFile(tmp_path) as archive:
                bad = archive.testzip()
            if bad:
                raise SourceError(f"{url}: corrupt member {bad}")
            put_file(filesystem, tmp_path, path)
        finally:
            os.unlink(tmp_path)
    return digest.hexdigest(), written
