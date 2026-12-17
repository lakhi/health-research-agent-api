"""Keeps the HeX knowledge base in step with its sources: u:Cloud papers, the members CSV, the news feed.

Runs in the scheduled ``hex-gig-knowledge-sync`` job only, never in the API (#42). The diff, the
identity marker, the deletion guard and the write rules live in ``knowledge_base/content_sync.py``,
shared with the SSC sync; this module lists the three HeX sources and says how to insert each.

Why this replaced ``Knowledge.ainsert(..., skip_if_exists=True)`` on every app start:

* agno's skip path still calls ``_update_content``, which UPDATEs the metadata of every chunk of
  every skipped document. Each restart rewrote all ~26k rows (674k updates in a month), which
  scattered the table on disk and made a cold search ~9x slower.
* Nothing ever removed a document whose source was gone: a publication deleted from u:Cloud stayed
  searchable.
* News was keyed by title, so an article whose title changed was stored again under the new title
  and the old copy was never removed. News is keyed by its feed ``guid`` here.

Papers can't be keyed by content name: all of a member's PDFs share ``HeX Research - <member>``, so
their key is the u:Cloud path, kept in the sync marker.
"""

import logging

from agno.knowledge import Knowledge
from agno.knowledge.reader.pdf_reader import PDFReader

from knowledge_base.content_sync import (
    SourceItem,
    StoredItem,
    SyncAborted,
    SyncReport,
    apply_plan,
    decode_sync_marker,
    encode_sync_marker,
    fingerprint_of,
    is_complete,
    plan_sync,
    stored_contents,
)
from knowledge_base.hex_gig_knowledge_base import (
    build_research_paper_metadata,
    get_member_profiles_data,
    match_member_papers,
    research_paper_name,
)
from knowledge_base.hex_gig_rss_knowledge import RSS_SOURCE_TYPE, get_rss_news_data
from services.nextcloud_pdf_provider import NextcloudPDFProvider

logger = logging.getLogger(__name__)

# Re-exported for the HeX tests and callers that import them from here.
__all__ = [
    "SourceItem",
    "StoredItem",
    "SyncAborted",
    "SyncReport",
    "decode_sync_marker",
    "encode_sync_marker",
    "fingerprint_of",
    "plan_sync",
    "sync_member_profiles",
    "sync_news",
    "sync_research_papers",
]

RESEARCH_PAPER_SOURCE_TYPE = "research_paper"
MEMBER_PROFILE_SOURCE_TYPE = "member_profile"


async def sync_research_papers(knowledge: Knowledge, provider: NextcloudPDFProvider, reader: PDFReader) -> SyncReport:
    """Mirror the PDFs in u:Cloud member folders. Only new or changed PDFs are downloaded."""
    report = SyncReport(source="research papers")

    remote = await provider.discover()
    source = [
        SourceItem(
            key=pdf.remote_path,
            # The member's CSV fields are stored with every chunk of their papers, so a CSV
            # correction (a fixed profile URL) has to reach the papers too, not only the file.
            fingerprint=fingerprint_of(pdf.entry.fingerprint, member_metadata),
            payload=(pdf, member_metadata),
        )
        for pdf, member_metadata in match_member_papers(remote)
    ]
    report.seen = len(source)

    stored = []
    for content_id, c in await stored_contents(knowledge, RESEARCH_PAPER_SOURCE_TYPE):
        key, fingerprint = decode_sync_marker(c.description)
        stored.append(StoredItem(content_id=content_id, key=key, fingerprint=fingerprint, complete=is_complete(c)))
    unidentified = [item for item in stored if item.key is None]
    if unidentified:
        # Inserting alongside rows we can't match to a file would duplicate every paper, and
        # deleting them blind is exactly what the guard is for. Fail closed and say how to recover.
        raise SyncAborted(
            f"{len(unidentified)} stored research papers carry no sync identity (stored before the sync job "
            f"existed). Drop the HeX knowledge tables and let this job rebuild them."
        )

    async def insert(item: SourceItem) -> None:
        pdf, member_metadata = item.payload
        local_path = await provider.download(pdf)
        await knowledge.ainsert(
            name=research_paper_name(member_metadata),
            description=encode_sync_marker(item.key, item.fingerprint),
            path=str(local_path),
            reader=reader,
            metadata=build_research_paper_metadata(member_metadata, local_path),
            skip_if_exists=False,
            upsert=False,
        )

    return await apply_plan(knowledge, plan_sync(source, stored), insert, report, RESEARCH_PAPER_SOURCE_TYPE)


async def sync_member_profiles(knowledge: Knowledge) -> SyncReport:
    """Mirror the members CSV: one profile per member."""
    report = SyncReport(source="member profiles")

    source = [
        SourceItem(
            key=profile["name"],
            fingerprint=fingerprint_of(profile["text_content"], profile["metadata"]),
            payload=profile,
        )
        for profile in get_member_profiles_data()
    ]
    report.seen = len(source)

    stored = []
    for content_id, c in await stored_contents(knowledge, MEMBER_PROFILE_SOURCE_TYPE):
        key, fingerprint = decode_sync_marker(c.description)
        # A profile's name is unique, so rows stored before the marker existed are still
        # identifiable; with no fingerprint they are replaced once and carry a marker after.
        stored.append(
            StoredItem(content_id=content_id, key=key or c.name, fingerprint=fingerprint, complete=is_complete(c))
        )

    async def insert(item: SourceItem) -> None:
        profile = item.payload
        await knowledge.ainsert(
            name=profile["name"],
            description=encode_sync_marker(item.key, item.fingerprint),
            text_content=profile["text_content"],
            metadata=profile["metadata"],
            skip_if_exists=False,
            upsert=False,
        )

    return await apply_plan(knowledge, plan_sync(source, stored), insert, report, MEMBER_PROFILE_SOURCE_TYPE)


async def sync_news(knowledge: Knowledge) -> SyncReport:
    """Mirror the network's news feed, keyed by each article's ``guid``.

    The feed lists the site's whole news archive (back to Nov 2024), not a rolling window, so an
    article missing from it has been removed from the site, or is a stale copy from before a title
    change — either way it should go. Either feed failing raises inside ``get_rss_news_data``
    before anything is compared.
    """
    report = SyncReport(source="news")

    items = get_rss_news_data()
    source = [
        SourceItem(key=item["metadata"]["guid"], fingerprint=item["metadata"]["content_hash"], payload=item)
        for item in items
    ]
    report.seen = len(source)

    stored = []
    for content_id, c in await stored_contents(knowledge, RSS_SOURCE_TYPE):
        metadata = c.metadata or {}
        # An article without a guid can't match any feed item, so it counts as gone from the feed.
        key = metadata.get("guid") or f"no-guid:{content_id}"
        stored.append(
            StoredItem(
                content_id=content_id, key=key, fingerprint=metadata.get("content_hash"), complete=is_complete(c)
            )
        )

    async def insert(item: SourceItem) -> None:
        article = item.payload
        await knowledge.ainsert(
            name=article["name"],
            text_content=article["text_content"],
            metadata=article["metadata"],
            skip_if_exists=False,
            upsert=False,
        )

    return await apply_plan(knowledge, plan_sync(source, stored), insert, report, RSS_SOURCE_TYPE)
