"""Keeps the SSC knowledge base in step with the SSC Psychologie website (#51).

Runs in the scheduled ``ssc-psych-knowledge-sync`` job only, never in the API. One crawl of the site
(``services/ssc_web_scraper.py``) gives two sources, pages and documents, each synced through
``knowledge_base/content_sync.py``: new items are inserted, changed ones replaced, and items that left
the site deleted.

**Keys.** A page or document is keyed by its URL, the address the agent cites. A page is fingerprinted
by its text and metadata; a document by the SHA-256 of the downloaded file and its metadata, so a form
replaced at the same URL is read again.

**Deletions are confirmed one by one.** An item missing from the crawl is deleted only when its own
URL now answers 404/410. One that still loads was only unlinked, so it stays: its link still works.
One that can't be reached stays too, and is reported as held back so the run fails visibly; the next
run checks it again. A short crawl (an aborted connection on a menu page) can therefore never delete
anything, while a renamed section is cleaned up in one run: between 10 and 17 Dec 2026 the SSC moved
24 pages from ``/so-schliessen-sie-ihr-masterstudium-ab/`` to ``/abschlussphase/``, which HeX's
20% guard would have held back for a human to clear.

**Rows from before the sync.** The API's old startup load stored items without a sync marker. They
are identified by their ``source_url`` and replaced once; afterwards they carry a marker.
"""

import asyncio
import logging
from collections.abc import Callable, Sequence

from agno.knowledge import Knowledge
from agno.knowledge.reader.docx_reader import DocxReader
from agno.knowledge.reader.pdf_reader import PDFReader

from knowledge_base.content_sync import (
    SourceItem,
    StoredItem,
    SyncPlan,
    SyncReport,
    apply_plan,
    decode_sync_marker,
    encode_sync_marker,
    fingerprint_of,
    is_complete,
    plan_sync,
    stored_contents,
)
from services.ssc_web_scraper import SiteCrawl, is_url_gone

logger = logging.getLogger(__name__)

PAGE_SOURCE_TYPES = ("web_page",)
DOCUMENT_SOURCE_TYPES = ("pdf_document", "word_document")

# True: answers 404/410. False: still loads. None: can't be reached.
GoneCheck = Callable[[str], bool | None]


async def _stored_items(knowledge: Knowledge, source_types: Sequence[str]) -> list[StoredItem]:
    items = []
    for content_id, content in await stored_contents(knowledge, source_types):
        key, fingerprint = decode_sync_marker(content.description)
        if key is None:
            # Stored by the old startup load: no marker, but its URL names it. With no fingerprint
            # it is replaced once, and carries a marker from then on.
            key = (content.metadata or {}).get("source_url")
        if key is None:
            logger.warning(
                "Stored content %s (%r) has neither a sync marker nor a URL; left alone", content_id, content.name
            )
        items.append(StoredItem(content_id=content_id, key=key, fingerprint=fingerprint, complete=is_complete(content)))
    return items


async def _plan(source: list[SourceItem], stored: list[StoredItem], is_gone: GoneCheck, label: str) -> SyncPlan:
    """Plan the sync, deleting a vanished item only once its URL confirms it is gone."""
    # No fraction guard: every deletion below is confirmed by its own URL, so a whole renamed
    # section can go in one run. With the allowance at 100%, every vanished item lands in delete.
    plan = plan_sync(source, stored, max_delete_fraction=1.0)
    source_keys = {item.key for item in source}

    verdicts: dict[str, bool | None] = {}
    confirmed: list[StoredItem] = []
    still_online: set[str] = set()
    for item in plan.delete:
        if item.key in source_keys:
            # A surplus copy of an item that is still on the site: a duplicate, not a removal.
            confirmed.append(item)
            continue
        url = item.key or ""
        if url not in verdicts:
            verdicts[url] = await asyncio.to_thread(is_gone, url)
        if verdicts[url] is True:
            confirmed.append(item)
        elif verdicts[url] is None:
            plan.held_back.append(item)
        else:
            still_online.add(url)
    plan.delete = confirmed

    if still_online:
        logger.warning(
            "%s: %d items are no longer linked from the site but still load, so they are kept: %s",
            label,
            len(still_online),
            ", ".join(sorted(still_online)),
        )
    unreachable = sorted(url for url, verdict in verdicts.items() if verdict is None)
    if unreachable:
        logger.error(
            "%s: %d items missing from the crawl could not be checked, so they are kept until a run can: %s",
            label,
            len(unreachable),
            ", ".join(unreachable),
        )
    return plan


async def sync_pages(knowledge: Knowledge, crawl: SiteCrawl, is_gone: GoneCheck = is_url_gone) -> SyncReport:
    report = SyncReport(source="web pages")
    source = [
        SourceItem(
            key=page["metadata"]["source_url"],
            fingerprint=fingerprint_of(page["name"], page["text_content"], page["metadata"]),
            payload=page,
        )
        for page in crawl.pages
    ]
    report.seen = len(source)

    async def insert(item: SourceItem) -> None:
        page = item.payload
        await knowledge.ainsert(
            name=page["name"],
            description=encode_sync_marker(item.key, item.fingerprint),
            text_content=page["text_content"],
            metadata=page["metadata"],
            skip_if_exists=False,
            upsert=False,
        )

    stored = await _stored_items(knowledge, PAGE_SOURCE_TYPES)
    plan = await _plan(source, stored, is_gone, report.source)
    return await apply_plan(knowledge, plan, insert, report, PAGE_SOURCE_TYPES)


async def sync_documents(
    knowledge: Knowledge,
    crawl: SiteCrawl,
    pdf_reader: PDFReader,
    docx_reader: DocxReader,
    is_gone: GoneCheck = is_url_gone,
) -> SyncReport:
    report = SyncReport(source="documents")
    source = [
        SourceItem(
            key=document["metadata"]["source_url"],
            fingerprint=fingerprint_of(document["name"], document["sha256"], document["metadata"]),
            payload=document,
        )
        for document in crawl.documents
    ]
    report.seen = len(source)

    async def insert(item: SourceItem) -> None:
        document = item.payload
        common = {
            "name": document["name"],
            "description": encode_sync_marker(item.key, item.fingerprint),
            "metadata": document["metadata"],
            "skip_if_exists": False,
            "upsert": False,
        }
        if "text_content" in document:
            # A PDF locked with a real password: its download stub, so the agent can still cite the form.
            await knowledge.ainsert(text_content=document["text_content"], **common)
            return
        path = str(document["path"])
        reader = pdf_reader if path.lower().endswith(".pdf") else docx_reader
        await knowledge.ainsert(path=path, reader=reader, **common)

    stored = await _stored_items(knowledge, DOCUMENT_SOURCE_TYPES)
    plan = await _plan(source, stored, is_gone, report.source)
    return await apply_plan(knowledge, plan, insert, report, DOCUMENT_SOURCE_TYPES)


async def sync_ssc_site(
    knowledge: Knowledge,
    crawl: SiteCrawl,
    pdf_reader: PDFReader,
    docx_reader: DocxReader,
    is_gone: GoneCheck = is_url_gone,
) -> list[SyncReport]:
    """Bring the stored pages and documents in step with one crawl of the site."""
    if crawl.unreachable:
        logger.warning(
            "%d URLs were unreachable in this crawl; anything missing because of them is checked before deletion: %s",
            len(crawl.unreachable),
            ", ".join(sorted(crawl.unreachable)[:10]),
        )
    return [
        await sync_pages(knowledge, crawl, is_gone),
        await sync_documents(knowledge, crawl, pdf_reader, docx_reader, is_gone),
    ]
