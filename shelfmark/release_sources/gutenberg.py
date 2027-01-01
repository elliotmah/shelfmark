"""Opt-in Project Gutenberg EPUB source backed by the Gutendex catalog."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar
from urllib.parse import urljoin, urlsplit
from zipfile import BadZipFile, ZipFile

import requests

from shelfmark.config.env import TMP_DIR
from shelfmark.core.config import config
from shelfmark.core.settings_registry import CheckboxField, SettingsField, register_settings
from shelfmark.download import network
from shelfmark.download.postprocess.policy import get_supported_formats
from shelfmark.release_sources import (
    BrowseRecord,
    DownloadHandler,
    Release,
    ReleaseProtocol,
    ReleaseSource,
    SourceUnavailableError,
    register_handler,
    register_source,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from threading import Event

    from shelfmark.core.models import DownloadTask
    from shelfmark.core.search_plan import ReleaseSearchPlan
    from shelfmark.metadata_providers import BookMetadata

_CATALOG = "https://gutendex.com/books/"
_HOST = "www.gutenberg.org"
_SOURCE = "gutenberg"
_TIMEOUT = (5, 15)
_MAX_BYTES = 100 * 1024 * 1024
_REDIRECTS = {301, 302, 303, 307, 308}


@register_settings("gutenberg_config", "Project Gutenberg", icon="download", order=48)
def gutenberg_settings() -> list[SettingsField]:
    """Settings for the independent public-domain catalog."""
    return [
        CheckboxField(
            key="GUTENBERG_ENABLED",
            label="Enable Project Gutenberg",
            description=(
                "Search the Gutendex catalog and download EPUBs from Project Gutenberg. "
                "Only records marked public domain in the US are included. Check the "
                "copyright status of the edition in your own jurisdiction before downloading."
            ),
            default=False,
        ),
    ]


def _book_id(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    match = re.fullmatch(r"(?:gutenberg:)?([1-9][0-9]{0,8})", str(value))
    return int(match.group(1)) if match else None


def _download_url_allowed(url: str, book_id: int) -> bool:
    """Accept only HTTPS Gutenberg EPUB paths for this particular catalog record."""
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc != _HOST or parts.query or parts.fragment:
            return False
        return bool(
            re.fullmatch(
                rf"/(?:ebooks/{book_id}\.epub(?:3)?(?:\.images|\.noimages)?"
                rf"|cache/epub/{book_id}/pg{book_id}(?:-images|-noimages)?(?:-3)?\.epub(?:3)?)",
                parts.path,
            )
        )
    except ValueError:
        return False


def _eligible(record: dict[str, Any]) -> bool:
    """Require an explicit public-domain flag and a recognized EPUB link."""
    book_id = _book_id(record.get("id"))
    formats = record.get("formats")
    if book_id is None or record.get("copyright") is not False or not isinstance(formats, dict):
        return False
    url = formats.get("application/epub+zip")
    return isinstance(url, str) and _download_url_allowed(url, book_id)


def _catalog_records(params: dict[str, str]) -> list[dict[str, Any]]:
    """Read one page from the catalog; never follow arbitrary pagination URLs."""
    try:
        with network.get_session().get(
            _CATALOG,
            params={**params, "copyright": "false"},
            timeout=_TIMEOUT,
            allow_redirects=False,
        ) as response:
            if response.status_code != 200:
                raise SourceUnavailableError(
                    f"Project Gutenberg catalog unavailable (HTTP {response.status_code})"
                )
            payload = response.json()
    except (requests.exceptions.RequestException, ValueError) as exc:
        raise SourceUnavailableError(
            f"Project Gutenberg catalog unavailable ({type(exc).__name__})"
        ) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise SourceUnavailableError("Project Gutenberg catalog returned invalid data")
    return [item for item in payload["results"] if isinstance(item, dict) and _eligible(item)]


def _get_book(book_id: int) -> dict[str, Any] | None:
    return next(
        (
            record
            for record in _catalog_records({"ids": str(book_id)})
            if _book_id(record.get("id")) == book_id
        ),
        None,
    )


def _authors(record: dict[str, Any]) -> str:
    people = record.get("authors")
    if not isinstance(people, list):
        return ""
    return "; ".join(
        person["name"]
        for person in people
        if isinstance(person, dict) and isinstance(person.get("name"), str)
    )


def _language(record: dict[str, Any], preferred: list[str] | None = None) -> str | None:
    values = record.get("languages")
    if not isinstance(values, list):
        return None
    languages = [value for value in values if isinstance(value, str)]
    if preferred:
        return next((value for value in languages if value in preferred), None)
    return languages[0] if languages else None


def _release(record: dict[str, Any], languages: list[str] | None = None) -> Release:
    book_id = _book_id(record["id"])
    language = _language(record, languages)
    title = str(record.get("title") or "Untitled")
    return Release(
        source=_SOURCE,
        source_id=f"{_SOURCE}:{book_id}",
        title=title,
        format="epub",
        language=language,
        info_url=f"https://{_HOST}/ebooks/{book_id}",
        protocol=ReleaseProtocol.HTTP,
        indexer="Project Gutenberg",
        content_type="ebook",
        # Do not send a client-supplied download URL back to the handler.
        extra={"author": _authors(record), "language": language},
    )


@register_source(_SOURCE)
class GutenbergSource(ReleaseSource):
    """Search and browse Project Gutenberg without Anna's Archive."""

    name = _SOURCE
    display_name = "Project Gutenberg"
    supported_content_types: ClassVar[list[str]] = ["ebook"]

    def is_available(self) -> bool:
        return config.get("GUTENBERG_ENABLED", False) is True

    def search_results_are_releases(self) -> bool:
        return True

    def search(
        self,
        book: BookMetadata,
        plan: ReleaseSearchPlan,
        *,
        expand_search: bool = False,
        content_type: str = "ebook",
    ) -> list[Release]:
        if not self.is_available() or content_type != "ebook":
            return []
        if "epub" not in get_supported_formats():
            return []
        filters = plan.source_filters
        if filters and filters.format and "epub" not in [f.lower() for f in filters.format]:
            return []

        if book.provider == _SOURCE and (book_id := _book_id(book.provider_id)):
            record = _get_book(book_id)
            records = [record] if record else []
        else:
            query = plan.manual_query or plan.primary_query or book.title
            if filters:
                query = " ".join(
                    dict.fromkeys(
                        part
                        for part in [query, *(filters.title or []), *(filters.author or [])]
                        if part
                    )
                )
            if not query.strip():
                return []
            params = {"search": query.strip()}
            if plan.languages:
                params["languages"] = ",".join(plan.languages)
            records = _catalog_records(params)

        return [
            _release(record, plan.languages)
            for record in records
            if not plan.languages or _language(record, plan.languages)
        ]

    def get_record(
        self, record_id: str, *, fetch_download_count: bool = True
    ) -> BrowseRecord | None:
        book_id = _book_id(record_id)
        if book_id is None or not self.is_available():
            return None
        record = _get_book(book_id)
        if record is None:
            return None
        release = _release(record)
        count = record.get("download_count")
        return BrowseRecord(
            id=release.source_id,
            title=release.title,
            source=_SOURCE,
            author=_authors(record),
            language=release.language,
            format="epub",
            downloads=count if fetch_download_count and isinstance(count, int) else None,
            source_url=release.info_url,
        )


def _valid_epub(path: Path) -> bool:
    """Check the EPUB container without extracting untrusted archive contents."""
    try:
        with ZipFile(path) as archive:
            mimetype = archive.getinfo("mimetype")
            return (
                mimetype.file_size == len(b"application/epub+zip")
                and archive.read(mimetype) == b"application/epub+zip"
                and "META-INF/container.xml" in archive.namelist()
            )
    except BadZipFile, KeyError, OSError, RuntimeError:
        return False


@register_handler(_SOURCE)
class GutenbergHandler(DownloadHandler):
    """Revalidate catalog rights and fetch the official EPUB, with cancellation."""

    def download(
        self,
        task: DownloadTask,
        cancel_flag: Event,
        progress_callback: Callable[[float], None],
        status_callback: Callable[[str, str | None], None],
    ) -> str | None:
        path: Path | None = None
        success = False

        def fail(message: str) -> None:
            if not cancel_flag.is_set():
                status_callback("error", message)

        try:
            if cancel_flag.is_set():
                return None
            if config.get("GUTENBERG_ENABLED", False) is not True:
                fail("Project Gutenberg is disabled")
                return None
            book_id = _book_id(task.task_id)
            if book_id is None or task.format != "epub":
                fail("Invalid Project Gutenberg EPUB identifier")
                return None
            status_callback("resolving", "Checking the Project Gutenberg catalog")
            record = _get_book(book_id)
            if record is None:
                fail("No eligible EPUB found in the catalog")
                return None
            url = record["formats"]["application/epub+zip"]

            for _ in range(5):
                if cancel_flag.is_set():
                    return None
                if not _download_url_allowed(url, book_id):
                    fail("Unexpected Project Gutenberg download URL")
                    return None
                with network.get_session().get(
                    url, stream=True, timeout=(10, 60), allow_redirects=False
                ) as response:
                    if response.status_code in _REDIRECTS:
                        location = response.headers.get("Location")
                        if not location:
                            fail("Invalid Project Gutenberg redirect")
                            return None
                        url = urljoin(url, location)
                        continue
                    if response.status_code != 200:
                        fail("Project Gutenberg download unavailable")
                        return None
                    total = int(response.headers.get("Content-Length") or 0)
                    if total < 0 or total > _MAX_BYTES:
                        fail("Project Gutenberg EPUB exceeds download limit")
                        return None
                    status_callback("downloading", "")
                    with tempfile.NamedTemporaryFile(
                        dir=TMP_DIR, prefix=f"gutenberg-{book_id}-", suffix=".epub", delete=False
                    ) as output:
                        path = Path(output.name)
                        written = 0
                        for chunk in response.iter_content(chunk_size=128 * 1024):
                            if cancel_flag.is_set():
                                return None
                            written += len(chunk)
                            if written > _MAX_BYTES:
                                fail("Project Gutenberg EPUB exceeds download limit")
                                return None
                            output.write(chunk)
                            if total:
                                progress_callback(min(99.0, written * 100 / total))
                    if cancel_flag.is_set():
                        return None
                    if not _valid_epub(path):
                        fail("Project Gutenberg returned an invalid EPUB")
                        return None
                    progress_callback(100.0)
                    success = True
                    return str(path)
        except (
            SourceUnavailableError,
            requests.exceptions.RequestException,
            OSError,
            ValueError,
        ) as exc:
            fail(str(exc))
            return None
        else:
            fail("Too many Project Gutenberg redirects")
            return None
        finally:
            if path is not None and not success:
                path.unlink(missing_ok=True)
            if cancel_flag.is_set() and not success:
                status_callback("cancelled", "Cancelled")

    def cancel(self, task_id: str) -> bool:
        return False
