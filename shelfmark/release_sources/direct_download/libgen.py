"""Adapter for the existing independent LibGen release source."""

import re
from dataclasses import replace
from threading import Event
from typing import TYPE_CHECKING

from shelfmark.core.models import DownloadTask
from shelfmark.release_sources.direct_download.common import (
    book_matches_requested_languages,
    get_supported_formats,
    normalize_requested_languages,
)
from shelfmark.release_sources.libgen.handler import LibgenHandler
from shelfmark.release_sources.libgen.source import LibgenSource

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from shelfmark.core.search_plan import ReleaseSearchPlan
    from shelfmark.metadata_providers import BookMetadata
    from shelfmark.release_sources import BrowseRecord


_MD5 = re.compile(r"[0-9a-f]{32}", re.IGNORECASE)


def _qualify(record: BrowseRecord) -> BrowseRecord:
    return replace(
        record, id=f"libgen:{record.id.lower()}", source="direct_download", content="ebook"
    )


class LibgenProvider:
    """Independent catalogue search; use the existing handler for native records."""

    id = "libgen"
    display_name = "LibGen"

    def __init__(self) -> None:
        self._source = LibgenSource()

    def is_enabled(self) -> bool:
        return self._source.is_available()

    def handles(self, url: str) -> bool:
        # Only explicitly qualified IDs belong to this provider; legacy raw MD5s
        # must continue to route through their original Anna's Archive cascade.
        return False

    def search(
        self,
        book: BookMetadata,
        plan: ReleaseSearchPlan,
        *,
        expand_search: bool = False,
        content_type: str = "ebook",
    ) -> list[BrowseRecord]:
        if not self.is_enabled() or content_type != "ebook":
            return []
        filters = plan.source_filters
        formats = {
            fmt.casefold()
            for fmt in (filters.format if filters and filters.format else get_supported_formats())
        }
        languages = normalize_requested_languages(plan.languages)
        records = self._source.search_records(book, plan, content_type=content_type, strict=True)
        return [
            _qualify(record)
            for record in records
            if _MD5.fullmatch(record.id)
            and (not formats or (record.format or "").casefold() in formats)
            and book_matches_requested_languages(record.language, languages)
        ]

    def get_record(
        self, record_id: str, *, fetch_download_count: bool = True
    ) -> BrowseRecord | None:
        if not self.is_enabled() or not _MD5.fullmatch(record_id):
            return None
        record = self._source.get_record(record_id, fetch_download_count=fetch_download_count)
        return _qualify(record) if record and _MD5.fullmatch(record.id) else None

    def download(
        self,
        book_info: BrowseRecord,
        book_path: Path,
        progress_callback: Callable[[float], None] | None,
        cancel_flag: Event | None,
        status_callback: Callable[[str, str | None], None] | None,
    ) -> str | None:
        native_id = book_info.id.removeprefix("libgen:")
        if not self.is_enabled() or not _MD5.fullmatch(native_id):
            return None
        task = DownloadTask(
            task_id=f"libgen:{native_id}",
            source="libgen",
            title=book_info.title,
            author=book_info.author,
            year=book_info.year,
            format=book_info.format,
            size=book_info.size,
        )
        return LibgenHandler().download(
            task,
            cancel_flag if cancel_flag is not None else Event(),
            progress_callback or (lambda _progress: None),
            status_callback or (lambda _status, _message: None),
            book_path=book_path,
        )
