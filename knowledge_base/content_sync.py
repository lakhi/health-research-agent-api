"""Keeps a knowledge base in step with a source: insert what is new, replace what changed, delete what is gone.

Shared by the HeX sync (``knowledge_base/hex_gig_sync.py``, #42) and the SSC sync
(``knowledge_base/ssc_psych_sync.py``, #51). Each run lists the source, compares it with what is
stored, and touches only the difference. A run where nothing changed writes nothing.

**Identity.** Each stored item needs a key that names its source item. The key and a fingerprint of
the source version are kept in the content row's ``description`` (see ``encode_sync_marker``). Not in
``metadata``: agno advertises every metadata key to the model as a filter it may use, and free-text
keys are exactly how invented filter values emptied searches in #47.

**Deletion guard.** A listing that comes back short (an outage, an expired token, an empty feed)
must not wipe the knowledge base. Deletions of items that vanished from a source are held back, and
the run is reported as failed, when they exceed ``MAX_DELETE_FRACTION`` of the stored items (with a
floor of ``MIN_DELETE_ALLOWANCE`` so small collections can still lose one or two). A listing that
fails outright raises before anything is compared, so it deletes nothing.

**Writes.** Items are inserted with ``upsert=False``: every stored copy is removed first, and agno's
upsert path embeds every chunk twice (``aembed_before_replace``, then again per batch). agno does
not raise when embedding fails — it marks the content row FAILED or PARTIAL — so after writing,
each source re-reads its rows and counts any that did not complete as a failure of the run.
"""

import hashlib
import json
import logging
import math
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from agno.knowledge import Knowledge
from agno.knowledge.content import Content, ContentStatus

logger = logging.getLogger(__name__)

# The marker's version tag. It says "hex" because HeX was first; it is a format tag, not a project
# name, and changing it would leave every stored HeX row without an identity.
SYNC_MARKER_VERSION = "hex-sync/1"

MAX_DELETE_FRACTION = 0.2
MIN_DELETE_ALLOWANCE = 2


class SyncAborted(RuntimeError):
    """The stored state can't be reconciled safely, so the source was left untouched."""


@dataclass(frozen=True)
class SourceItem:
    """One item a source currently has. ``payload`` is whatever its inserter needs."""

    key: str
    fingerprint: str
    payload: Any = None


@dataclass(frozen=True)
class StoredItem:
    """One stored content row, as the sync sees it. ``key`` is None when it can't be identified."""

    content_id: str
    key: str | None
    fingerprint: str | None
    complete: bool


@dataclass
class SyncPlan:
    insert: list[SourceItem] = field(default_factory=list)
    # Every stored copy of the key is removed before the new version is inserted.
    replace: list[tuple[list[StoredItem], SourceItem]] = field(default_factory=list)
    delete: list[StoredItem] = field(default_factory=list)
    # Items gone from the source whose removal the guard held back.
    held_back: list[StoredItem] = field(default_factory=list)
    unchanged: int = 0


@dataclass
class SyncReport:
    source: str
    seen: int = 0
    unchanged: int = 0
    inserted: int = 0
    replaced: int = 0
    deleted: int = 0
    held_back: int = 0
    failed: int = 0
    # Stored rows left FAILED, PARTIAL or still processing after the run; the next run redoes them.
    incomplete: int = 0
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.failed == 0 and self.held_back == 0 and self.incomplete == 0

    def summary(self) -> str:
        return (
            f"{self.source}: {self.seen} in source, {self.unchanged} unchanged, {self.inserted} inserted, "
            f"{self.replaced} replaced, {self.deleted} deleted, {self.held_back} deletions held back, "
            f"{self.failed} failed, {self.incomplete} incomplete" + (f" — {self.error}" if self.error else "")
        )


def fingerprint_of(*parts: Any) -> str:
    """A stable digest of the parts, for detecting that a source item changed."""
    encoded = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:32]


def encode_sync_marker(key: str, fingerprint: str) -> str:
    return json.dumps(
        {"sync": SYNC_MARKER_VERSION, "key": key, "fingerprint": fingerprint}, ensure_ascii=False, sort_keys=True
    )


def decode_sync_marker(description: str | None) -> tuple[str | None, str | None]:
    """``(key, fingerprint)`` from a content description, or ``(None, None)`` if it carries none."""
    if not description:
        return None, None
    try:
        marker = json.loads(description)
    except (TypeError, ValueError):
        return None, None
    if not isinstance(marker, dict) or marker.get("sync") != SYNC_MARKER_VERSION:
        return None, None
    key, fingerprint = marker.get("key"), marker.get("fingerprint")
    return (key if isinstance(key, str) else None), (fingerprint if isinstance(fingerprint, str) else None)


def plan_sync(
    source: Sequence[SourceItem],
    stored: Sequence[StoredItem],
    *,
    max_delete_fraction: float = MAX_DELETE_FRACTION,
    min_delete_allowance: int = MIN_DELETE_ALLOWANCE,
) -> SyncPlan:
    """Decide what to insert, replace and delete so that ``stored`` matches ``source``.

    A stored copy is current only if its fingerprint matches and its ingestion completed; anything
    else is replaced, which is also how a run interrupted mid-load resumes. Surplus copies of a
    key that is still current are removed without counting against the guard — they are
    duplicates, not data the source dropped. Stored items with no key are the caller's concern
    and are ignored here.
    """
    plan = SyncPlan()

    copies_by_key: dict[str, list[StoredItem]] = {}
    for stored_item in stored:
        if stored_item.key is not None:
            copies_by_key.setdefault(stored_item.key, []).append(stored_item)
    stored_keys = len(copies_by_key)

    seen_keys: set[str] = set()
    for source_item in source:
        if source_item.key in seen_keys:
            logger.warning("Source lists %r twice; keeping the first", source_item.key)
            continue
        seen_keys.add(source_item.key)

        copies = copies_by_key.pop(source_item.key, [])
        current = next((c for c in copies if c.complete and c.fingerprint == source_item.fingerprint), None)
        if current is not None:
            plan.unchanged += 1
            plan.delete.extend(c for c in copies if c is not current)
        elif copies:
            plan.replace.append((copies, source_item))
        else:
            plan.insert.append(source_item)

    vanished = [copy for copies in copies_by_key.values() for copy in copies]
    allowance = max(min_delete_allowance, math.floor(max_delete_fraction * stored_keys))
    if len(copies_by_key) > allowance:
        plan.held_back = vanished
    else:
        plan.delete.extend(vanished)

    return plan


def is_complete(content: Content) -> bool:
    status = content.status
    return (status.value if isinstance(status, ContentStatus) else status) == ContentStatus.COMPLETED.value


async def stored_contents(knowledge: Knowledge, source_types: str | Sequence[str]) -> list[tuple[str, Content]]:
    """``(content_id, content)`` for every stored row whose ``source_type`` is one of ``source_types``."""
    wanted = {source_types} if isinstance(source_types, str) else set(source_types)
    contents, _ = await knowledge.aget_content()
    return [(c.id, c) for c in contents if c.id and (c.metadata or {}).get("source_type") in wanted]


async def apply_plan(
    knowledge: Knowledge,
    plan: SyncPlan,
    insert: Callable[[SourceItem], Awaitable[None]],
    report: SyncReport,
    source_types: str | Sequence[str],
) -> SyncReport:
    """Carry out a plan, item by item. One item failing never stops the rest."""

    async def remove(item: StoredItem) -> bool:
        # Deletes the chunks by content_id, then the content row; returns False (keeping the row
        # for the next run to retry) when the chunk delete fails.
        try:
            if await knowledge.aremove_content_by_id(item.content_id):
                return True
        except Exception:
            logger.exception("Error removing content %s", item.content_id)
        report.failed += 1
        logger.error("Could not remove content %s; it will be retried on the next run", item.content_id)
        return False

    async def remove_all(copies: list[StoredItem]) -> bool:
        # Incomplete copies go first and the first failure stops the rest, so an item never
        # loses its last usable copy without the new version taking its place.
        for copy in sorted(copies, key=lambda c: c.complete):
            if not await remove(copy):
                return False
        return True

    for stored in plan.delete:
        if await remove(stored):
            report.deleted += 1

    for copies, item in plan.replace:
        if not await remove_all(copies):
            continue
        try:
            await insert(item)
            report.replaced += 1
        except Exception:
            report.failed += 1
            logger.exception("Could not re-insert %r; it will be retried on the next run", item.key)

    for item in plan.insert:
        try:
            await insert(item)
            report.inserted += 1
        except Exception:
            report.failed += 1
            logger.exception("Could not insert %r; it will be retried on the next run", item.key)

    report.unchanged = plan.unchanged
    report.held_back = len(plan.held_back)
    incomplete = [c for _, c in await stored_contents(knowledge, source_types) if not is_complete(c)]
    report.incomplete = len(incomplete)
    for c in incomplete:
        logger.error("%s: %r did not finish ingesting (%s)", report.source, c.name, c.status_message)
    if plan.held_back:
        logger.error(
            "%s: %d stored items are gone from the source, more than the deletion guard allows; none were "
            "removed. Check the source; if the removals are intended, delete them by hand or re-run with a "
            "higher allowance.",
            report.source,
            len(plan.held_back),
        )
    logger.info(report.summary())
    return report
