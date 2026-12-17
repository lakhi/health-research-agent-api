"""
Unit tests for the SSC Psychologie web scraper.

Tests URL parsing, content extraction, metadata schema, and language detection.
Run with: pytest tests/knowledge_base/test_ssc_psych_knowledge.py -v
"""

from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest
import requests
from pypdf import PdfWriter

from services.ssc_web_scraper import (
    _content_hash,
    _detect_language,
    _extract_main_content,
    _extract_page_title,
    _is_document_url,
    _is_site_page,
    _text_language,
)

SITE = "https://ssc-psychologie.univie.ac.at"


def _docx_bytes(text: str) -> bytes:
    import docx

    document = docx.Document()
    document.add_paragraph(text)
    buf = BytesIO()
    document.save(buf)
    return buf.getvalue()


def _pdf_bytes(user_password: str | None = None) -> bytes:
    """Minimal valid one-page PDF; AES-encrypted when a password is given
    (empty string = owner-locked only, like the real SSC forms)."""
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    if user_password is not None:
        writer.encrypt(user_password=user_password, owner_password="owner", algorithm="AES-128")
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


class TestLanguageDetection:
    """Tests for URL-based language detection."""

    def test_german_url(self):
        assert _detect_language(f"{SITE}/weitere-services/anerkennungen") == "de"

    def test_english_url(self):
        assert _detect_language(f"{SITE}/en/doktorat/doctoral-programme-in-psychology") == "en"

    def test_english_home(self):
        assert _detect_language(f"{SITE}/en/") == "en"

    def test_german_home(self):
        assert _detect_language(f"{SITE}/") == "de"


class TestLinkClassification:
    """Which links the crawl follows as pages and which it collects as documents."""

    def test_site_page_is_followed(self):
        assert _is_site_page(f"{SITE}/bachelor-psychologie/im-studium")

    def test_other_host_is_not_a_page(self):
        assert not _is_site_page("https://www.univie.ac.at/studium/")

    def test_robots_disallowed_paths_are_skipped(self):
        assert not _is_site_page(f"{SITE}/suche?q=test")
        assert not _is_site_page(f"{SITE}/search")
        assert not _is_site_page(f"{SITE}/news/feed.xml")

    def test_fileadmin_and_mailto_are_not_pages(self):
        assert not _is_site_page(f"{SITE}/fileadmin/user_upload/ssc-psychologie/logo.png")
        assert not _is_site_page("mailto:ssc.psychologie@univie.ac.at")

    def test_documents_on_allowed_hosts(self):
        assert _is_document_url(
            f"{SITE}/fileadmin/user_upload/ssc-psychologie/Anerkennungen/Pruefung_der_Anrechenbarkeit.docx"
        )
        assert _is_document_url("https://mtbl.univie.ac.at/storage/media/mtbl02/2025_2026/2025_2026_240.pdf")
        assert _is_document_url("https://senat.univie.ac.at/fileadmin/user_upload/senat/MA_Psychologie_Version2017.PDF")

    def test_documents_elsewhere_are_ignored(self):
        """The SSC pages link a statistics textbook on github.io; it must stay out of the KB."""
        assert not _is_document_url("https://statsthinking21.github.io/statsthinking21-core-site/StatsThinking21.pdf")

    def test_other_file_types_are_ignored(self):
        assert not _is_document_url(f"{SITE}/fileadmin/user_upload/ssc-psychologie/table.xlsx")


class TestContentExtraction:
    """Tests for page content extraction."""

    def test_extracts_from_content_main(self):
        from bs4 import BeautifulSoup

        html = """
        <html><body>
            <nav>Navigation</nav>
            <div class="content-main"><p>Main content here</p></div>
            <footer>Footer</footer>
        </body></html>
        """
        soup = BeautifulSoup(html, "html.parser")
        content = _extract_main_content(soup)
        assert "Main content here" in content
        assert "Navigation" not in content
        assert "Footer" not in content

    def test_extracts_page_title_from_h1(self):
        from bs4 import BeautifulSoup

        html = "<html><head><title>Page Title</title></head><body><h1>H1 Title</h1></body></html>"
        soup = BeautifulSoup(html, "html.parser")
        assert _extract_page_title(soup) == "H1 Title"

    def test_falls_back_to_title_tag(self):
        from bs4 import BeautifulSoup

        html = "<html><head><title>Page Title</title></head><body><p>No h1</p></body></html>"
        soup = BeautifulSoup(html, "html.parser")
        assert _extract_page_title(soup) == "Page Title"


class TestContentHash:
    """Tests for content deduplication hashing."""

    def test_same_content_same_hash(self):
        assert _content_hash("hello world") == _content_hash("hello world")

    def test_different_content_different_hash(self):
        assert _content_hash("hello") != _content_hash("world")

    def test_hash_is_hex_string(self):
        h = _content_hash("test")
        assert len(h) == 64  # SHA-256 produces 64 hex characters
        assert all(c in "0123456789abcdef" for c in h)


class _FakeSite:
    """A small site shaped like the relaunched SSC site, served through a mocked session."""

    PAGES = {
        "/": """<html><head><title>SSC</title></head><body>
            <nav><a href="/bachelor-psychologie/im-studium">Bachelor</a><a href="/en/">English</a></nav>
            <main><h1>Willkommen beim SSC Psychologie</h1>
              <p>Das StudienServiceCenter ist die Anlaufstelle für studienorganisatorische Fragen.</p>
              <div class="accordion"><a href="/fileadmin/user_upload/ssc-psychologie/Notbetrieb_Website/Guidelines.pdf">Guidelines (PDF)</a></div>
              <a href="https://statsthinking21.github.io/statsthinking21-core-site/StatsThinking21.pdf">Lehrbuch</a>
              <a href="mailto:ssc.psychologie@univie.ac.at">Mail</a>
              <a href="/suche">Suche</a>
            </main>
            <footer><a href="/impressum">Impressum</a><a href="/sitemap">Sitemap</a></footer>
        </body></html>""",
        "/en/": """<html><body><main><h1>Welcome to the SSC Psychology</h1>
            <p>The Student Service Center is the contact point for organisational questions.</p></main></body></html>""",
        "/sitemap": """<html><body><main><h1>Sitemap</h1>
            <a href="/weitere-services/anerkennungen">Anerkennungen</a>
            <a href="/bachelor-psychologie/im-studium#top">Bachelor</a></main></body></html>""",
        "/impressum": """<html><body><main><h1>Impressum</h1>
            <p>Medieninhaberin und Herausgeberin: Universität Wien, Universitätsring 1, 1010 Wien.</p></main></body></html>""",
        "/bachelor-psychologie/im-studium": """<html><body><main><h1>Im Studium</h1>
            <p>Hier finden Sie Informationen zu Lehrveranstaltungen, Prüfungen und Praktika im Bachelorstudium.</p>
            <a href="https://mtbl.univie.ac.at/storage/media/mtbl02/2025_2026/2025_2026_240.pdf">Curriculum (PDF)</a>
            </main></body></html>""",
        "/weitere-services/anerkennungen": """<html><body><main><h1>Anerkennungen</h1>
            <p>Über die Anerkennung entscheidet die Studienprogrammleitung im Einzelfall.</p>
            <a href="/fileadmin/user_upload/ssc-psychologie/Anerkennungen/Pruefung_der_Anrechenbarkeit.docx">Formular</a>
            <a href="/fileadmin/user_upload/ssc-psychologie/Anerkennungen/Antrag_Anerkennung.pdf?v=2">Antrag</a>
            </main></body></html>""",
    }

    def __init__(
        self,
        pdf_overrides: dict[str, bytes] | None = None,
        down: bool = False,
        file_overrides: dict[str, bytes] | None = None,
    ):
        self.pdf_overrides = pdf_overrides or {}
        # Keyed by URL path, for files that share a name but not their content.
        self.file_overrides = file_overrides or {}
        self.down = down
        self.pages = dict(self.PAGES)
        self.requested: list[str] = []

    def get(self, url, timeout=None):
        self.requested.append(url)
        response = MagicMock()
        response.raise_for_status = MagicMock()
        path = url.removeprefix(SITE) or "/"
        if url.lower().endswith((".pdf", ".docx")):
            response.headers = {"content-type": "application/octet-stream"}
            filename = url.rsplit("/", 1)[-1]
            if path in self.file_overrides:
                response.content = self.file_overrides[path]
            elif filename in self.pdf_overrides:
                response.content = self.pdf_overrides[filename]
            elif filename.lower().endswith(".pdf"):
                response.content = _pdf_bytes()
            else:
                response.content = b"fake docx bytes"
        elif self.down or path not in self.pages:
            response.status_code = 404
            response.raise_for_status.side_effect = requests.HTTPError("404 Not Found", response=response)
        else:
            response.headers = {"content-type": "text/html; charset=utf-8"}
            response.text = self.pages[path]
        return response

    def session(self):
        session = MagicMock()
        session.get.side_effect = self.get
        return session


@patch("services.ssc_web_scraper.time.sleep")
class TestScrapeSite:
    """The whole-site crawl and the document downloads (mocked HTTP)."""

    def _crawl(self, site: _FakeSite):
        from services.ssc_web_scraper import crawl_ssc_site

        with patch("services.ssc_web_scraper._get_session", return_value=site.session()):
            return crawl_ssc_site()

    def _scrape(self, site: _FakeSite):
        crawl = self._crawl(site)
        return crawl.pages, crawl.documents

    def test_pages_are_found_through_menus_and_the_sitemap(self, mock_sleep):
        pages, _ = self._scrape(_FakeSite())
        urls = {p["metadata"]["source_url"] for p in pages}
        assert urls == {
            f"{SITE}/",
            f"{SITE}/en/",
            f"{SITE}/bachelor-psychologie/im-studium",
            f"{SITE}/weitere-services/anerkennungen",
        }

    def test_sitemap_and_impressum_are_followed_but_not_stored(self, mock_sleep):
        site = _FakeSite()
        pages, _ = self._scrape(site)
        assert f"{SITE}/sitemap" in site.requested
        assert f"{SITE}/impressum" in site.requested
        assert not any(p["metadata"]["page_title"] in ("Sitemap", "Impressum") for p in pages)

    def test_robots_disallowed_pages_are_not_requested(self, mock_sleep):
        site = _FakeSite()
        self._scrape(site)
        assert not any("/suche" in url for url in site.requested)

    def test_each_page_is_fetched_once(self, mock_sleep):
        """The sitemap links a page with a #fragment that the menu already linked without one."""
        site = _FakeSite()
        self._scrape(site)
        assert site.requested.count(f"{SITE}/bachelor-psychologie/im-studium") == 1

    def test_transient_page_failure_is_retried(self, mock_sleep):
        """The SSC server aborts connections now and then; one abort lost a page in the 10 Dec live crawl."""
        site = _FakeSite()
        real_get = site.get
        failed: list[str] = []

        def flaky_get(url, timeout=None):
            if url.endswith("/weitere-services/anerkennungen") and not failed:
                failed.append(url)
                raise requests.ConnectionError("Remote end closed connection without response")
            return real_get(url, timeout=timeout)

        site.get = flaky_get  # type: ignore[method-assign]
        pages, _ = self._scrape(site)
        assert any(p["metadata"]["source_url"].endswith("/weitere-services/anerkennungen") for p in pages)

    def test_page_metadata_schema(self, mock_sleep):
        pages, _ = self._scrape(_FakeSite())
        page = next(p for p in pages if p["metadata"]["source_url"] == f"{SITE}/en/")
        assert page["name"] == "SSC Page - Welcome to the SSC Psychology"
        assert page["metadata"]["source_type"] == "web_page"
        assert page["metadata"]["language"] == "en"
        assert page["metadata"]["page_title"] == "Welcome to the SSC Psychology"
        assert len(page["metadata"]["content_hash"]) == 64

    def test_documents_from_every_page_and_allowed_host(self, mock_sleep):
        _, docs = self._scrape(_FakeSite())
        urls = {d["metadata"]["source_url"] for d in docs}
        assert urls == {
            f"{SITE}/fileadmin/user_upload/ssc-psychologie/Notbetrieb_Website/Guidelines.pdf",
            f"{SITE}/fileadmin/user_upload/ssc-psychologie/Anerkennungen/Pruefung_der_Anrechenbarkeit.docx",
            # Query string dropped, so the cited link is the plain file URL
            f"{SITE}/fileadmin/user_upload/ssc-psychologie/Anerkennungen/Antrag_Anerkennung.pdf",
            "https://mtbl.univie.ac.at/storage/media/mtbl02/2025_2026/2025_2026_240.pdf",
        }

    def test_docx_files_are_word_documents(self, mock_sleep):
        _, docs = self._scrape(_FakeSite())
        docx = [d for d in docs if str(d["path"]).endswith(".docx")]
        assert len(docx) == 1
        assert docx[0]["metadata"]["source_type"] == "word_document"
        assert "DOCX" in docx[0]["name"]

    def test_pdfs_keep_pdf_metadata(self, mock_sleep):
        _, docs = self._scrape(_FakeSite())
        pdfs = [d for d in docs if str(d.get("path", "")).endswith(".pdf")]
        assert len(pdfs) == 3
        assert all(d["metadata"]["source_type"] == "pdf_document" for d in pdfs)

    def test_unreachable_site_fails_loudly(self, mock_sleep):
        """After the relaunch the old start paths returned 404 and nothing was ingested, silently."""
        with pytest.raises(RuntimeError, match="found no pages"):
            self._scrape(_FakeSite(down=True))

    def test_transient_download_failure_is_retried(self, mock_sleep):
        """A single connection abort must not lose the document (observed live:
        SL.P4_E_Registration_for_defense_2016.pdf, RemoteDisconnected)."""
        site = _FakeSite()
        real_get = site.get
        failed: list[str] = []

        def flaky_get(url, timeout=None):
            if url.endswith("Guidelines.pdf") and not failed:
                failed.append(url)
                raise requests.ConnectionError("Remote end closed connection without response")
            return real_get(url, timeout=timeout)

        site.get = flaky_get  # type: ignore[method-assign]
        _, docs = self._scrape(site)
        assert any(d["metadata"]["source_url"].endswith("Guidelines.pdf") for d in docs)

    def test_user_password_pdf_becomes_download_stub(self, mock_sleep):
        """A PDF locked with a real user password cannot be parsed — the agent
        must still be able to cite the download link via a stub document."""
        _, docs = self._scrape(_FakeSite(pdf_overrides={"Guidelines.pdf": _pdf_bytes(user_password="secret")}))
        item = next(d for d in docs if d["metadata"]["source_url"].endswith("Guidelines.pdf"))
        assert "path" not in item
        assert item["metadata"]["source_url"] in item["text_content"]
        assert item["metadata"]["source_type"] == "pdf_document"

    def test_owner_locked_pdf_is_decrypted_in_place(self, mock_sleep):
        """Owner-locked PDFs (empty user password, like the real SSC forms) must be
        decrypted so the reader can embed their text."""
        from pypdf import PdfReader

        _, docs = self._scrape(_FakeSite(pdf_overrides={"Guidelines.pdf": _pdf_bytes(user_password="")}))
        item = next(d for d in docs if d["metadata"]["source_url"].endswith("Guidelines.pdf"))
        assert "path" in item
        assert PdfReader(str(item["path"])).is_encrypted is False

    def test_a_complete_crawl_reports_nothing_unreachable(self, mock_sleep):
        assert self._crawl(_FakeSite()).unreachable == set()

    def test_a_page_that_is_gone_is_not_unreachable(self, mock_sleep):
        """A 404 means the page left the site, which the sync may act on; it is not retried."""
        site = _FakeSite()
        site.pages["/en/"] += '<a href="/removed-page">Old link</a>'
        crawl = self._crawl(site)
        assert crawl.unreachable == set()
        assert site.requested.count(f"{SITE}/removed-page") == 1

    def test_a_page_that_keeps_failing_is_unreachable(self, mock_sleep):
        """An aborted connection on every retry says nothing about whether the page still exists."""
        site = _FakeSite()
        real_get = site.get

        def broken_get(url, timeout=None):
            if url.endswith("/weitere-services/anerkennungen"):
                raise requests.ConnectionError("Remote end closed connection without response")
            return real_get(url, timeout=timeout)

        site.get = broken_get  # type: ignore[method-assign]
        crawl = self._crawl(site)
        assert crawl.unreachable == {f"{SITE}/weitere-services/anerkennungen"}

    def test_a_file_that_keeps_failing_is_unreachable(self, mock_sleep):
        site = _FakeSite()
        real_get = site.get

        def broken_get(url, timeout=None):
            if url.endswith("Guidelines.pdf"):
                raise requests.Timeout("read timed out")
            return real_get(url, timeout=timeout)

        site.get = broken_get  # type: ignore[method-assign]
        crawl = self._crawl(site)
        assert {url.rsplit("/", 1)[-1] for url in crawl.unreachable} == {"Guidelines.pdf"}

    def test_files_with_the_same_name_in_different_folders_stay_apart(self, mock_sleep):
        """The old site had a bachelor and a master '2_Leitfaden_…' under one name; the second
        download used to overwrite the first before either was read."""
        bachelor = "/fileadmin/user_upload/ssc-psychologie/Bachelor/Leitfaden.docx"
        master = "/fileadmin/user_upload/ssc-psychologie/Master/Leitfaden.docx"
        site = _FakeSite(file_overrides={bachelor: b"bachelor version", master: b"master version"})
        site.pages["/en/"] += f'<a href="{bachelor}">B</a><a href="{master}">M</a>'
        _, docs = self._scrape(site)
        by_url = {d["metadata"]["source_url"]: d for d in docs}
        assert by_url[f"{SITE}{bachelor}"]["path"].read_bytes() == b"bachelor version"
        assert by_url[f"{SITE}{master}"]["path"].read_bytes() == b"master version"
        assert by_url[f"{SITE}{bachelor}"]["sha256"] != by_url[f"{SITE}{master}"]["sha256"]

    def test_document_language_comes_from_its_text_not_its_name(self, mock_sleep):
        """The old rule read any name ending in 'e.docx' as English, e.g. '…_DE.docx'."""
        german = "/fileadmin/user_upload/ssc-psychologie/Aufnahme_als_Praktikumsstelle_DE.docx"
        english = "/fileadmin/user_upload/ssc-psychologie/Information_for_external_reviewers.docx"
        site = _FakeSite(
            file_overrides={
                german: _docx_bytes(
                    "Die Praktikumsstelle bestätigt, dass die Studierende das Praktikum mit der Betreuung absolviert."
                ),
                english: _docx_bytes("This information is for the external reviewers of the thesis and the defense."),
            }
        )
        site.pages["/en/"] += f'<a href="{german}">DE</a><a href="{english}">EN</a>'
        _, docs = self._scrape(site)
        by_url = {d["metadata"]["source_url"]: d for d in docs}
        assert by_url[f"{SITE}{german}"]["metadata"]["language"] == "de"
        assert by_url[f"{SITE}{english}"]["metadata"]["language"] == "en"

    def test_is_url_gone_tells_gone_from_online_from_unreachable(self, mock_sleep):
        from services.ssc_web_scraper import is_url_gone

        site = _FakeSite()
        real_get = site.get

        def get(url, timeout=None):
            if url.endswith("/flaky"):
                raise requests.ConnectionError("Remote end closed connection without response")
            return real_get(url, timeout=timeout)

        site.get = get  # type: ignore[method-assign]
        with patch("services.ssc_web_scraper._get_session", return_value=site.session()):
            assert is_url_gone(f"{SITE}/removed-page") is True
            assert is_url_gone(f"{SITE}/weitere-services/anerkennungen") is False
            assert is_url_gone(f"{SITE}/flaky") is None


class TestTextLanguage:
    def test_german_text(self):
        assert _text_language("Der Antrag ist mit dem Formular an das SSC zu senden, nicht per Post.") == "de"

    def test_english_text(self):
        assert _text_language("Send the form to the SSC and attach your transcript of records.") == "en"

    def test_bilingual_form_counts_as_german(self):
        assert (
            _text_language("Name / name: Datum der Prüfung und die Unterschrift / date of the exam and signature")
            == "de"
        )

    def test_no_text_defaults_to_german(self):
        assert _text_language("") == "de"


class TestNonEmptyReaders:
    """Blank documents (image-only pages, empty chunks) 400 against the Azure
    embedder and land in the vector table without embeddings — the readers
    must drop them before upsert."""

    def test_blank_pdf_page_produces_no_documents(self, tmp_path):
        from knowledge_base.ssc_psych_knowledge_base import NonEmptyPDFReader

        pdf_path = tmp_path / "blank.pdf"
        pdf_path.write_bytes(_pdf_bytes())
        assert NonEmptyPDFReader().read(pdf_path) == []
