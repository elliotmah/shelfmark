"""Offline regression coverage for independent Direct Download catalogues."""

from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from shelfmark.core.models import SearchFilters
from shelfmark.release_sources import BrowseRecord, Release, SourceUnavailableError
from shelfmark.release_sources.direct_download import handler, registry
from shelfmark.release_sources.direct_download.libgen import LibgenProvider
from shelfmark.release_sources.direct_download.source import (
    DirectDownloadSource,
    _deduplicate_releases,
)
from shelfmark.release_sources.libgen import scraper
from shelfmark.release_sources.libgen.handler import LibgenHandler
from shelfmark.release_sources.libgen.source import LibgenSource

_HASH = "0123456789abcdef0123456789abcdef"
_OTHER_HASH = "abcdef0123456789abcdef0123456789"


@pytest.fixture
def independent_source(monkeypatch):
    monkeypatch.setattr(
        registry.config,
        "get",
        lambda key, default=None: True if key == "DIRECT_DOWNLOAD_ENABLED" else default,
    )
    monkeypatch.setattr(registry.AnnasArchiveProvider, "is_enabled", lambda self: False)
    monkeypatch.setattr(registry.OceanofPDFProvider, "is_enabled", lambda self: False)
    monkeypatch.setattr(LibgenSource, "is_available", lambda self: True)
    monkeypatch.setattr(
        LibgenSource,
        "search_records",
        lambda self, *args, **kwargs: [
            BrowseRecord(
                id=_HASH,
                title="Public-domain example",
                source="libgen",
                format="epub",
                language="en",
            ),
            BrowseRecord(
                id=_OTHER_HASH,
                title="Another edition",
                source="libgen",
                format="pdf",
                language="en",
            ),
        ],
    )
    return DirectDownloadSource()


def _plan():
    return SimpleNamespace(
        source_filters=SearchFilters(format=["epub"]),
        languages=["en"],
        manual_query="Example",
    )


def test_libgen_only_search_returns_qualified_record(independent_source):
    assert independent_source.is_available()
    assert [provider.id for provider in registry.enabled_providers()] == ["libgen"]
    releases = independent_source.search(SimpleNamespace(title="Example"), _plan())
    assert len(releases) == 1
    assert releases[0].source_id == f"libgen:{_HASH}"
    assert releases[0].source == "direct_download"
    assert releases[0].extra["direct_download_provider"] == "libgen"


def test_libgen_records_dispatch_without_anna(monkeypatch, independent_source, tmp_path):
    download = Mock(return_value=str(tmp_path / "book.epub"))
    monkeypatch.setattr(LibgenHandler, "download", download)
    record = BrowseRecord(
        id=f"libgen:{_HASH}", title="Example", source="direct_download", format="epub"
    )
    path = tmp_path / "book.epub"
    flag = Event()
    assert handler._download_book(record, path, cancel_flag=flag) == str(path)
    task = download.call_args.args[0]
    assert task.source == "libgen"
    assert task.task_id == f"libgen:{_HASH}"
    assert download.call_args.kwargs["book_path"] == path

    # An unqualified persisted ID is still owned by the legacy provider.
    assert registry.provider_for_record_id(_HASH).id == "annas_archive"


def test_disabled_or_invalid_native_id_never_dispatches(monkeypatch, tmp_path):
    monkeypatch.setattr(LibgenSource, "is_available", lambda self: True)
    download = Mock()
    monkeypatch.setattr(LibgenHandler, "download", download)
    record = BrowseRecord(id="libgen:invalid", title="Example", source="direct_download")
    assert LibgenProvider().download(record, tmp_path / "book.epub", None, None, None) is None
    download.assert_not_called()


def test_lookup_does_not_reroute_native_id(monkeypatch, independent_source):
    lookup = Mock(return_value=BrowseRecord(id=_HASH, title="Example", source="libgen"))
    monkeypatch.setattr(LibgenSource, "get_record", lookup)
    result = independent_source.get_record(f"libgen:{_HASH}")
    assert result.id == f"libgen:{_HASH}"
    assert result.source == "direct_download"
    lookup.assert_called_once_with(_HASH, fetch_download_count=True)


def test_strict_catalogue_failure_distinguishes_empty_table(monkeypatch):
    monkeypatch.setattr(scraper, "fetch_page", lambda *_args: None)
    with pytest.raises(SourceUnavailableError, match="catalogue unavailable"):
        scraper.search_libgen("Example", ["https://catalog.example"], max_results=5, strict=True)
    monkeypatch.setattr(scraper, "fetch_page", lambda *_args: '<table id="tablelibgen"></table>')
    assert (
        scraper.search_libgen("Example", ["https://catalog.example"], max_results=5, strict=True)
        == []
    )


def test_merge_exact_hash_preserves_preferred_result_and_provenance():
    aa = Release(
        source="direct_download",
        source_id=_HASH,
        title="Example",
        extra={"direct_download_provider": "annas_archive"},
    )
    libgen = Release(
        source="direct_download",
        source_id=f"libgen:{_HASH}",
        title="Example",
        extra={"direct_download_provider": "libgen"},
    )
    different = Release(
        source="direct_download", source_id=f"libgen:{_OTHER_HASH}", title="Example"
    )
    assert _deduplicate_releases([aa, libgen, different]) == [aa, different]
    assert aa.extra["direct_download_alternatives"] == [
        {"source_id": f"libgen:{_HASH}", "provider": "libgen"}
    ]


def test_unavailable_anna_does_not_prevent_libgen_search(monkeypatch, independent_source):
    monkeypatch.setattr(registry.AnnasArchiveProvider, "is_enabled", lambda self: True)
    monkeypatch.setattr(
        registry.AnnasArchiveProvider,
        "search",
        Mock(side_effect=SourceUnavailableError("catalogue offline")),
    )
    result = independent_source.search(SimpleNamespace(title="Example"), _plan())
    assert [release.source_id for release in result] == [f"libgen:{_HASH}"]


def test_answered_empty_provider_is_not_total_failure(monkeypatch, independent_source):
    monkeypatch.setattr(registry.AnnasArchiveProvider, "is_enabled", lambda self: True)
    monkeypatch.setattr(
        registry.AnnasArchiveProvider,
        "search",
        Mock(side_effect=SourceUnavailableError("catalogue offline")),
    )
    monkeypatch.setattr(LibgenSource, "search_records", lambda self, *args, **kwargs: [])
    assert independent_source.search(SimpleNamespace(title="Example"), _plan()) == []
