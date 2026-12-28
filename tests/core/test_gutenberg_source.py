"""Offline tests for the independent Project Gutenberg source."""

from io import BytesIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from zipfile import ZipFile

import pytest

from shelfmark.release_sources import gutenberg


def record(**overrides):
    return {
        "id": 1342,
        "title": "Pride and Prejudice",
        "authors": [{"name": "Austen, Jane"}],
        "copyright": False,
        "languages": ["en"],
        "formats": {"application/epub+zip": "https://www.gutenberg.org/ebooks/1342.epub3.images"},
        **overrides,
    }


@pytest.fixture(autouse=True)
def enable_source(monkeypatch):
    monkeypatch.setattr(gutenberg, "config", SimpleNamespace(get=lambda _key, _default: True))
    monkeypatch.setattr(gutenberg, "get_supported_formats", lambda: ["epub"])


@pytest.mark.parametrize("rights", [True, None, "false", 0])
def test_rejects_non_public_domain_or_unknown_rights(rights):
    assert not gutenberg._eligible(record(copyright=rights))


@pytest.mark.parametrize(
    "url",
    [
        "http://www.gutenberg.org/ebooks/1342.epub3.images",
        "https://example.com/ebooks/1342.epub3.images",
        "https://www.gutenberg.org.evil.example/ebooks/1342.epub3.images",
        "https://www.gutenberg.org/ebooks/42.epub3.images",
        "https://www.gutenberg.org/../../ebooks/1342.epub3.images",
        "https://www.gutenberg.org/cache/epub/1342/pg42-images.epub",
        "https://www.gutenberg.org/ebooks/1342.epub3.images?redirect=evil",
    ],
)
def test_rejects_untrusted_download_urls(url):
    assert not gutenberg._download_url_allowed(url, 1342)


def test_accepts_official_redirect_path():
    assert gutenberg._download_url_allowed(
        "https://www.gutenberg.org/cache/epub/1342/pg1342-images.epub", 1342
    )


def test_search_and_record(monkeypatch):
    catalog = Mock(return_value=[record()])
    monkeypatch.setattr(gutenberg, "_catalog_records", catalog)
    book = SimpleNamespace(provider="manual", provider_id="manual", title="Pride and Prejudice")
    plan = SimpleNamespace(
        source_filters=None,
        manual_query=None,
        primary_query="Pride and Prejudice Austen",
        languages=["en"],
    )
    source = gutenberg.GutenbergSource()
    results = source.search(book, plan)
    assert len(results) == 1
    assert results[0].source_id == "gutenberg:1342"
    assert results[0].format == "epub"
    assert results[0].download_url is None
    assert results[0].extra["author"] == "Austen, Jane"
    catalog.assert_called_once_with({"search": "Pride and Prejudice Austen", "languages": "en"})
    assert source.get_record("gutenberg:1342").title == "Pride and Prejudice"
    assert not source.search(book, plan, content_type="audiobook")


def test_disabled_source_does_not_search(monkeypatch):
    monkeypatch.setattr(gutenberg, "config", SimpleNamespace(get=lambda _key, default: default))
    catalog = Mock(side_effect=AssertionError("Disabled source must not query catalog"))
    monkeypatch.setattr(gutenberg, "_catalog_records", catalog)
    assert not gutenberg.GutenbergSource().search(Mock(), Mock())


def test_epub_signature(tmp_path):
    path = tmp_path / "book.epub"
    path.write_text("<html>error</html>")
    assert not gutenberg._valid_epub(path)
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", "<container/>")
    assert gutenberg._valid_epub(path)


def test_download_revalidates_record(monkeypatch):
    monkeypatch.setattr(gutenberg, "_get_book", Mock(return_value=None))
    session = Mock()
    monkeypatch.setattr(gutenberg.network, "get_session", session)
    status = Mock()
    task = SimpleNamespace(task_id="gutenberg:1342", format="epub")
    assert gutenberg.GutenbergHandler().download(task, Event(), Mock(), status) is None
    session.assert_not_called()
    status.assert_called_with("error", "No eligible EPUB found in the catalog")


def test_download_rejects_external_redirect(monkeypatch):
    monkeypatch.setattr(gutenberg, "_get_book", Mock(return_value=record()))
    response = Mock(status_code=302, headers={"Location": "https://example.com/book.epub"})
    context = Mock()
    context.__enter__ = Mock(return_value=response)
    context.__exit__ = Mock(return_value=False)
    session = Mock()
    session.get.return_value = context
    monkeypatch.setattr(gutenberg.network, "get_session", lambda: session)
    status = Mock()
    task = SimpleNamespace(task_id="gutenberg:1342", format="epub")
    assert gutenberg.GutenbergHandler().download(task, Event(), Mock(), status) is None
    assert session.get.call_count == 1
    status.assert_called_with("error", "Unexpected Project Gutenberg download URL")


def _mock_response(status_code=200, headers=None, chunks=()):
    response = MagicMock(status_code=status_code, headers=headers or {})
    response.__enter__.return_value = response
    response.iter_content.return_value = iter(chunks)
    return response


def test_catalog_filters_rights_and_unsafe_links(monkeypatch):
    response = _mock_response()
    response.json.return_value = {
        "results": [
            record(),
            record(id=42, copyright=True),
            record(id=43, formats={"application/epub+zip": "https://example.com/book.epub"}),
        ]
    }
    session = Mock()
    session.get.return_value = response
    monkeypatch.setattr(gutenberg.network, "get_session", lambda: session)
    assert gutenberg._catalog_records({"search": "Austen"}) == [record()]
    session.get.assert_called_once_with(
        gutenberg._CATALOG,
        params={"search": "Austen", "copyright": "false"},
        timeout=gutenberg._TIMEOUT,
        allow_redirects=False,
    )


def test_download_streams_an_epub_after_official_redirect(monkeypatch, tmp_path):
    buf = BytesIO()
    with ZipFile(buf, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", "<container/>")
    epub = buf.getvalue()
    redirect = "/cache/epub/1342/pg1342-images-3.epub"
    session = Mock()
    session.get.side_effect = [
        _mock_response(302, {"Location": redirect}),
        _mock_response(200, {"Content-Length": str(len(epub))}, [epub[:30], epub[30:]]),
    ]
    monkeypatch.setattr(gutenberg.network, "get_session", lambda: session)
    monkeypatch.setattr(gutenberg, "_get_book", lambda _id: record())
    monkeypatch.setattr(gutenberg, "TMP_DIR", tmp_path)
    task = SimpleNamespace(task_id="gutenberg:1342", format="epub")
    progress, status = Mock(), Mock()
    result = gutenberg.GutenbergHandler().download(task, Event(), progress, status)
    assert result is not None
    assert Path(result).read_bytes() == epub
    assert session.get.call_count == 2
    assert session.get.call_args.args[0] == f"https://www.gutenberg.org{redirect}"
    progress.assert_called_with(100.0)


def test_download_cancellation_removes_partial_file(monkeypatch, tmp_path):
    flag = Event()

    def chunks():
        yield b"partial data"
        flag.set()
        yield b"cancelled"

    session = Mock()
    session.get.return_value = _mock_response(200, chunks=chunks())
    monkeypatch.setattr(gutenberg.network, "get_session", lambda: session)
    monkeypatch.setattr(gutenberg, "_get_book", lambda _id: record())
    monkeypatch.setattr(gutenberg, "TMP_DIR", tmp_path)
    task = SimpleNamespace(task_id="gutenberg:1342", format="epub")
    status = Mock()
    assert gutenberg.GutenbergHandler().download(task, flag, Mock(), status) is None
    assert not list(tmp_path.iterdir())
    status.assert_called_with("cancelled", "Cancelled")
