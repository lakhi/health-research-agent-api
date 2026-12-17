"""
Web scraper for the SSC Psychologie website.

Crawls every page of https://ssc-psychologie.univie.ac.at/ (German and English), starting
from the home pages and the HTML sitemap, and downloads the PDF and Word documents those
pages link to. Preserves source URLs as metadata so the agent can cite them in responses.

The site was relaunched in autumn 2026: the old /studium/ and /downloads/ sections are
gone, and downloads now sit on the topic pages (some inside accordions, which are in the
static HTML).
"""

import hashlib
import logging
import re
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin, urlparse

import docx
import requests
from bs4 import BeautifulSoup, Tag
from pypdf import PdfReader, PdfWriter

logger = logging.getLogger(__name__)

BASE_URL = "https://ssc-psychologie.univie.ac.at"
SITE_HOST = urlparse(BASE_URL).netloc
# The HTML sitemap page links every page; sitemap.xml is empty on the relaunched site.
SEED_PATHS = ["/", "/en/", "/sitemap"]
# Followed for links but not stored: a link list and the legal notice hold no study information.
LINK_ONLY_PATHS = frozenset({"/sitemap", "/impressum"})
# From robots.txt.
DISALLOWED_PATH_PREFIXES = ("/search", "/suche")
DOCUMENT_EXTENSIONS = (".pdf", ".docx")
# Documents come only from the SSC site and the university's curriculum hosts (Mitteilungsblatt,
# Senat). Anything else the pages link to, such as a statistics textbook on github.io, stays out.
DOCUMENT_HOSTS = frozenset({SITE_HOST, "mtbl.univie.ac.at", "senat.univie.ac.at"})
REQUEST_DELAY_SECONDS = 0.5
REQUEST_TIMEOUT_SECONDS = 30
DOWNLOAD_RETRY_ATTEMPTS = 3
USER_AGENT = "UniVie-SSC-Psych-Agent/1.0 (research chatbot; +https://ssc-psychologie.univie.ac.at/)"
# A page or file answering with these is gone; anything else that fails may only be unreachable.
GONE_STATUS_CODES = frozenset({404, 410})

# Function words for telling a document's language from its text. Bilingual forms count as German,
# the site's main language.
_GERMAN_WORDS = frozenset(
    "der die das und ist nicht mit für zu eine ein den von im auf sie werden bei oder des als".split()
)
_ENGLISH_WORDS = frozenset("the and of to is for with be on are this you your or by an as at from".split())


@dataclass
class SiteCrawl:
    """One crawl of the SSC site: the page records, the document records, and what could not be reached."""

    pages: list[dict]
    documents: list[dict]
    # URLs that failed for a reason other than 404/410 after every retry (aborted connections,
    # timeouts, server errors). The page or file may still exist, and links on an unreachable page
    # were never seen, so a sync must not treat anything missing from this crawl as removed.
    unreachable: set[str] = field(default_factory=set)


def _get_session() -> requests.Session:
    """Create a requests session with appropriate headers."""
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    return session


def _get_with_retry(session: requests.Session, url: str, unreachable: set[str]) -> Optional[requests.Response]:
    """GET with retries: the SSC server occasionally aborts connections, for pages and files alike.

    Returns None when the URL is gone (404/410, not retried) or when every attempt failed; only
    the second case adds the URL to ``unreachable``.
    """
    for attempt in range(1, DOWNLOAD_RETRY_ATTEMPTS + 1):
        try:
            time.sleep(REQUEST_DELAY_SECONDS)
            response = session.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
            response.raise_for_status()
            return response
        except requests.RequestException as e:
            status = e.response.status_code if e.response is not None else None
            if status in GONE_STATUS_CODES:
                logger.info(f"Gone ({status}): {url}")
                return None
            if attempt < DOWNLOAD_RETRY_ATTEMPTS:
                logger.info(f"Attempt {attempt}/{DOWNLOAD_RETRY_ATTEMPTS} failed for {url}: {e} — retrying")
            else:
                logger.warning(f"Failed to fetch {url} after {DOWNLOAD_RETRY_ATTEMPTS} attempts: {e}")
    unreachable.add(url)
    return None


def _unlock_pdf_in_place(path: Path) -> bool:
    """True when the PDF at `path` is readable, decrypting it in place if needed.

    The SSC forms are owner-locked (edit restrictions, empty user password) —
    pypdf opens those with decrypt(""). False means a real user password (or an
    unparseable file): the content is unreachable and the caller should embed a
    download stub instead.
    """
    try:
        reader = PdfReader(str(path))
        if not reader.is_encrypted:
            return True
        if not reader.decrypt(""):
            return False
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        with path.open("wb") as fh:
            writer.write(fh)
        logger.info(f"Decrypted owner-locked PDF: {path.name}")
        return True
    except Exception as e:
        logger.warning(f"Could not unlock PDF {path.name}: {e}")
        return False


def _href_of(link: Tag) -> str:
    """Return a link's href as a plain string.

    BeautifulSoup types attribute access as ``str | Sequence[str]`` because HTML permits
    multi-valued attributes (class, rel). href never is one, so narrow it here rather than
    at every crawl site.
    """
    href = link.get("href")
    if href is None:
        return ""
    if isinstance(href, str):
        return href
    return " ".join(href)


def _normalize_url(url: str) -> str:
    """scheme://host/path without query or fragment, so each page or file has one key."""
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"


def _is_document_url(url: str) -> bool:
    """A PDF or Word file on one of the allowed document hosts."""
    parsed = urlparse(url)
    return parsed.netloc in DOCUMENT_HOSTS and parsed.path.lower().endswith(DOCUMENT_EXTENSIONS)


def _is_site_page(url: str) -> bool:
    """An HTML page of the SSC site that robots.txt lets us crawl."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.netloc != SITE_HOST:
        return False
    path = parsed.path
    return not (
        path.startswith(DISALLOWED_PATH_PREFIXES)
        or path.endswith("feed.xml")
        or path.startswith("/fileadmin/")
        or path.lower().endswith(DOCUMENT_EXTENSIONS)
    )


def _detect_language(url: str) -> str:
    """Detect language from URL path. /en/ prefix = English, otherwise German."""
    return "en" if "/en/" in urlparse(url).path else "de"


def _text_language(text: str) -> str:
    """ "en" when English function words clearly outnumber German ones, otherwise "de"."""
    words = re.findall(r"[a-zäöüß]+", text.lower())
    german = sum(word in _GERMAN_WORDS for word in words)
    english = sum(word in _ENGLISH_WORDS for word in words)
    return "en" if english > 2 * german else "de"


def _document_language(path: Path) -> str:
    """Language of a downloaded PDF or Word file, read from its first pages.

    File names don't say it: the old rule took any name ending in "e.pdf" or "e.docx" for English,
    so "…-Psychologie.pdf" and "…_DE.docx" were labelled English.
    """
    try:
        if path.suffix.lower() == ".pdf":
            text = "\n".join((page.extract_text() or "") for page in PdfReader(str(path)).pages[:3])
        else:
            text = "\n".join(paragraph.text for paragraph in docx.Document(str(path)).paragraphs[:200])
    except Exception as e:
        logger.warning(f"Could not read {path.name} to detect its language: {e}")
        return "de"
    return _text_language(text)


def _extract_main_content(soup: BeautifulSoup) -> str:
    """
    Extract the main content text from an SSC page, stripping navigation,
    footer, and sidebar elements.
    """
    # Try common content area selectors for TYPO3 (used by univie.ac.at)
    content_selectors = [
        "div.content-main",
        "div#content",
        "main",
        "article",
        "div.tx-felogin-pi1",  # fallback
    ]

    content_area = None
    for selector in content_selectors:
        content_area = soup.select_one(selector)
        if content_area:
            break

    if not content_area:
        # Fallback: use the body but strip known non-content elements
        content_area = soup.find("body")

    if not content_area:
        return ""

    # Remove navigation, footer, sidebar elements
    for tag in content_area.select("nav, footer, .nav, .footer, .sidebar, .breadcrumb, script, style, noscript"):
        tag.decompose()

    text = content_area.get_text(separator="\n", strip=True)
    # Collapse multiple blank lines
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _extract_page_title(soup: BeautifulSoup) -> str:
    """Extract page title from h1 or title tag."""
    h1 = soup.find("h1")
    if h1:
        return h1.get_text(strip=True)
    title = soup.find("title")
    if title:
        return title.get_text(strip=True)
    return "Untitled"


def _content_hash(text: str) -> str:
    """Generate SHA-256 hash of content for deduplication."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _page_record(url: str, soup: BeautifulSoup) -> Optional[dict]:
    """Knowledge-base record for one crawled page, or None when it has too little text."""
    title = _extract_page_title(soup)
    content = _extract_main_content(soup)
    if not content or len(content) < 50:
        logger.debug(f"Skipping {url} — insufficient content ({len(content)} chars)")
        return None
    language = _detect_language(url)
    logger.info(f"Scraped: {title} ({language}) — {url}")
    return {
        "name": f"SSC Page - {title}",
        "text_content": content,
        "metadata": {
            "source_type": "web_page",
            "source_url": url,
            "page_title": title,
            "language": language,
            "content_hash": _content_hash(content),
        },
    }


def _crawl_site(session: requests.Session, unreachable: set[str]) -> tuple[list[dict], set[str]]:
    """Breadth-first crawl of the whole SSC site.

    Returns the page records and the URLs of every document the pages link to. Pages that could
    not be fetched are added to ``unreachable``.
    """
    visited: set[str] = set()
    pages: list[dict] = []
    document_urls: set[str] = set()
    queue: list[str] = [f"{BASE_URL}{path}" for path in SEED_PATHS]

    while queue:
        url = _normalize_url(queue.pop(0))
        if url in visited:
            continue
        visited.add(url)

        response = _get_with_retry(session, url, unreachable)
        if response is None:
            continue

        if "text/html" not in response.headers.get("content-type", ""):
            continue

        soup = BeautifulSoup(response.text, "html.parser")

        # Collect links before extracting the content: extraction removes the navigation,
        # and the menus are where most pages are linked from.
        for link in soup.find_all("a", href=True):
            full_url = urljoin(url, _href_of(link))
            if _is_document_url(full_url):
                document_urls.add(_normalize_url(full_url))
            elif _is_site_page(full_url):
                page_url = _normalize_url(full_url)
                if page_url not in visited:
                    queue.append(page_url)

        if urlparse(url).path in LINK_ONLY_PATHS:
            continue
        page = _page_record(url, soup)
        if page:
            pages.append(page)

    return pages, document_urls


def _download_documents(session: requests.Session, document_urls: set[str], unreachable: set[str]) -> list[dict]:
    """Download the linked PDF and Word documents into a fixed temp directory.

    Returns a list of dicts, each with:
        - name: Document name for the knowledge base
        - path: Path to the downloaded file, or text_content holding a download stub
          for a PDF locked with a real password
        - sha256: digest of the downloaded bytes, for noticing a file replaced at the same URL
        - metadata: Dict with source_type, source_url, document_title, language
    """
    results: list[dict] = []
    if not document_urls:
        logger.warning("No documents linked from the SSC pages")
        return results

    tmp_dir = Path(tempfile.gettempdir()) / "ssc_psych_pdfs"
    tmp_dir.mkdir(exist_ok=True)
    logger.info(f"Downloading {len(document_urls)} documents to {tmp_dir}")

    for doc_url in sorted(document_urls):
        filename = Path(urlparse(doc_url).path).name
        if not filename:
            continue

        download = _get_with_retry(session, doc_url, unreachable)
        if download is None:
            continue

        # Prefixed with a digest of the URL: the site has different files with the same name in
        # different folders (bachelor and master versions of a guide), and the bare name let the
        # second download overwrite the first before either was read.
        local_path = tmp_dir / f"{hashlib.sha256(doc_url.encode('utf-8')).hexdigest()[:8]}_{filename}"
        local_path.write_bytes(download.content)

        filename_lower = filename.lower()
        source_type = "pdf_document" if filename_lower.endswith(".pdf") else "word_document"
        # Derive a human-readable title from the filename (strip extension)
        document_title = filename.rsplit(".", 1)[0].replace("_", " ").replace("-", " ")
        file_label = "PDF" if source_type == "pdf_document" else "DOCX"

        item: dict = {
            "name": f"SSC {file_label} - {document_title}",
            "sha256": hashlib.sha256(download.content).hexdigest(),
            "metadata": {
                "source_type": source_type,
                "source_url": doc_url,
                "document_title": document_title,
                "language": "de",
            },
        }
        if source_type == "pdf_document" and not _unlock_pdf_in_place(local_path):
            # Content is unreachable, but the agent must still be able to cite
            # the download link when a page tells students to fetch this form.
            item["text_content"] = (
                f"{document_title}: Dieses Formular ist als geschütztes PDF verfügbar; "
                f"Download unter {doc_url}. / This form is available as a protected PDF; "
                f"download it at {doc_url}."
            )
            logger.warning(f"Password-protected PDF (no empty-password unlock): {filename} — embedding download stub")
        else:
            item["path"] = local_path
            item["metadata"]["language"] = _document_language(local_path)

        results.append(item)
        logger.info(f"Downloaded: {filename} → {doc_url}")

    return results


def is_url_gone(url: str) -> Optional[bool]:
    """True when the URL answers 404/410, False when it still loads, None when it can't be reached."""
    unreachable: set[str] = set()
    if _get_with_retry(_get_session(), url, unreachable) is not None:
        return False
    return None if url in unreachable else True


def crawl_ssc_site() -> SiteCrawl:
    """Crawl the SSC Psychologie site and download the documents its pages link to.

    Page records carry text_content and metadata with source_type "web_page", source_url,
    page_title, language and content_hash; see _download_documents for the document records.

    Raises RuntimeError when the crawl finds no pages. The old scraper's start paths
    returned 404 after the relaunch and it quietly ingested nothing for months.
    """
    session = _get_session()
    unreachable: set[str] = set()
    pages, document_urls = _crawl_site(session, unreachable)
    if not pages:
        raise RuntimeError(f"SSC crawl found no pages starting from {BASE_URL}; the site structure may have changed")
    documents = _download_documents(session, document_urls, unreachable)
    logger.info(
        f"Crawled {len(pages)} pages and {len(documents)} documents from the SSC Psychologie website"
        + (f"; {len(unreachable)} URLs unreachable" if unreachable else "")
    )
    return SiteCrawl(pages=pages, documents=documents, unreachable=unreachable)
