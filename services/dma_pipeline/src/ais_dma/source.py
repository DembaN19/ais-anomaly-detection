"""Download and check the DMA archives; the original ZIP is only kept on request (D3)."""

from __future__ import annotations

import hashlib
import zipfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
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
    """URL of the archive of a day (older days use the legacy, year-prefixed name).

    Args:
        settings: Pipeline settings.
        day: Archive day.

    Returns:
        The archive URL.

    Raises:
        SourceError: If DMA_BASE_URL is empty.
    """
    if not settings.base_url:
        raise SourceError("DMA_BASE_URL is empty: set the archive directory")
    legacy = settings.legacy_until is not None and day <= settings.legacy_until
    pattern = settings.legacy_pattern if legacy else settings.archive_pattern
    return f"{settings.base_url.rstrip('/')}/{pattern.format(day=day)}"


_CHECKSUM_HEADERS = {"x-amz-checksum-mode": "ENABLED"}


def head(client: httpx.Client, url: str) -> dict[str, Any]:
    """HEAD request reporting what the server says about an archive.

    Args:
        client: HTTP client.
        url: Archive URL.

    Returns:
        Status code, size, last-modified, content type, ETag and published CRC64NVME
        (None when absent).
    """
    response = client.head(url, headers=_CHECKSUM_HEADERS)
    headers = response.headers
    return {
        "url": url,
        "status": response.status_code,
        "size_bytes": int(headers["content-length"]) if "content-length" in headers else None,
        "last_modified": headers.get("last-modified"),
        "content_type": headers.get("content-type"),
        "etag": headers.get("etag"),
        "crc64nvme": headers.get("x-amz-checksum-crc64nvme"),
    }


@dataclass(frozen=True)
class Archive:
    """A downloaded and verified archive, still on local disk."""

    url: str
    local_path: Path
    sha256: str
    size_bytes: int
    etag: str | None
    crc64nvme: str | None


def download_archive(client: httpx.Client, url: str, local_path: Path) -> Archive:
    """Download an archive to a local file and check it before anything reads it.

    Size against Content-Length and the CRC of every ZIP member are verified, so a broken
    transfer never reaches the Silver layer. On failure the local file is removed.

    Args:
        client: HTTP client.
        url: Archive URL.
        local_path: Where to write the ZIP (its directory must exist).

    Returns:
        The archive with its SHA-256, size and the server's ETag and CRC64NVME.

    Raises:
        SourceError: If the archive is absent, truncated or not a valid ZIP.
    """
    digest = hashlib.sha256()
    written = 0
    try:
        with local_path.open("wb") as sink:
            with client.stream("GET", url, headers=_CHECKSUM_HEADERS) as response:
                if response.status_code != 200:
                    raise SourceError(f"{url}: HTTP {response.status_code}")
                headers = response.headers
                for chunk in response.iter_bytes(1 << 20):
                    sink.write(chunk)
                    digest.update(chunk)
                    written += len(chunk)
        expected = headers.get("content-length")
        if expected is not None and int(expected) != written:
            raise SourceError(f"{url}: {written} bytes received, {expected} expected")
        _check_zip(url, local_path)
    except BaseException:
        local_path.unlink(missing_ok=True)
        raise
    return Archive(
        url=url,
        local_path=local_path,
        sha256=digest.hexdigest(),
        size_bytes=written,
        etag=headers.get("etag"),
        crc64nvme=headers.get("x-amz-checksum-crc64nvme"),
    )


# A day of DMA is ~3 GB of CSV compressed ~8x: far above, the archive is a decompression bomb.
MAX_UNZIPPED_BYTES = 40 * 1024**3
MAX_COMPRESSION_RATIO = 100


def _check_zip(url: str, path: Path) -> None:
    """Raise SourceError unless ``path`` is a sane ZIP whose members all pass their CRC.

    The declared sizes are checked before any member is decompressed, so a decompression bomb
    is refused without being expanded.
    """
    if not zipfile.is_zipfile(path):
        raise SourceError(f"{url}: not a ZIP archive")
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        unzipped = sum(m.file_size for m in members)
        packed = max(1, sum(m.compress_size for m in members))
        if unzipped > MAX_UNZIPPED_BYTES or unzipped / packed > MAX_COMPRESSION_RATIO:
            raise SourceError(
                f"{url}: {unzipped} bytes once unzipped, refused (decompression bomb)"
            )
        bad = archive.testzip()
    if bad:
        raise SourceError(f"{url}: corrupt member {bad}")


def keep_archive(archive: Archive, filesystem: fs.FileSystem, path: str) -> int:
    """Copy a verified archive to the object store (only when DMA_KEEP_ARCHIVES is set).

    Args:
        archive: The downloaded archive.
        filesystem: Target filesystem.
        path: Destination path of the ZIP.

    Returns:
        The stored size in bytes.
    """
    return put_file(filesystem, str(archive.local_path), path)
