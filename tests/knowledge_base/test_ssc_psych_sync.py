"""The SSC knowledge sync (#51): what it inserts, replaces and deletes, and when it deletes nothing."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from agno.knowledge import Knowledge

from knowledge_base.content_sync import decode_sync_marker
from knowledge_base.ssc_psych_sync import sync_ssc_site
from services.ssc_web_scraper import SiteCrawl

SITE = "https://ssc-psychologie.univie.ac.at"
PDF_READER = object()
DOCX_READER = object()


class FakeKnowledge:
    """Records what the sync does; stores what it inserts so a second run sees it."""

    def __init__(self, contents: list[SimpleNamespace] | None = None):
        self.contents = list(contents or [])
        self.inserted: list[dict[str, Any]] = []
        self.removed: list[str] = []
        self._next_id = 0

    async def aget_content(self):
        return list(self.contents), len(self.contents)

    async def aremove_content_by_id(self, content_id: str) -> bool:
        self.removed.append(content_id)
        self.contents = [c for c in self.contents if c.id != content_id]
        return True

    async def ainsert(self, **kwargs: Any) -> None:
        self.inserted.append(kwargs)
        self._next_id += 1
        self.contents.append(
            SimpleNamespace(
                id=f"new-{self._next_id}",
                name=kwargs["name"],
                metadata=kwargs.get("metadata") or {},
                description=kwargs.get("description"),
                status="completed",
                status_message=None,
            )
        )


def _page(path: str, text: str = "Inhalt") -> dict[str, Any]:
    return {
        "name": f"SSC Page - {path}",
        "text_content": text,
        "metadata": {"source_type": "web_page", "source_url": f"{SITE}{path}", "page_title": path, "language": "de"},
    }


def _doc(filename: str, sha256: str = "aaa", locked: bool = False) -> dict[str, Any]:
    source_type = "pdf_document" if filename.endswith(".pdf") else "word_document"
    item: dict[str, Any] = {
        "name": f"SSC - {filename}",
        "sha256": sha256,
        "metadata": {
            "source_type": source_type,
            "source_url": f"{SITE}/fileadmin/{filename}",
            "document_title": filename,
            "language": "de",
        },
    }
    if locked:
        item["text_content"] = f"{filename}: Download unter {SITE}/fileadmin/{filename}"
    else:
        item["path"] = Path(f"/tmp/{filename}")
    return item


PAGES = [_page(f"/seite-{i}") for i in range(10)]
DOCS = [_doc("Antrag.pdf"), _doc("Formular.docx"), _doc("Geschuetzt.pdf", locked=True)]


def _gone(url: str) -> bool | None:
    """Default URL check for the tests: whatever is missing from the crawl answers 404."""
    return True


def _sync(knowledge: FakeKnowledge, pages=PAGES, docs=DOCS, is_gone=_gone):
    crawl = SiteCrawl(pages=list(pages), documents=list(docs))
    return asyncio.run(
        sync_ssc_site(cast(Knowledge, knowledge), crawl, cast(Any, PDF_READER), cast(Any, DOCX_READER), is_gone)
    )


def _by_url(knowledge: FakeKnowledge) -> dict[str, SimpleNamespace]:
    return {c.metadata["source_url"]: c for c in knowledge.contents}


def test_first_run_stores_everything_and_a_second_run_changes_nothing():
    knowledge = FakeKnowledge()

    first = _sync(knowledge)
    assert [r.inserted for r in first] == [10, 3]
    assert all(r.ok for r in first)

    inserted_before = len(knowledge.inserted)
    second = _sync(knowledge)
    assert [r.unchanged for r in second] == [10, 3]
    assert len(knowledge.inserted) == inserted_before and knowledge.removed == []
    assert all(r.ok for r in second)


def test_each_row_carries_its_url_as_the_sync_key():
    knowledge = FakeKnowledge()
    _sync(knowledge)

    for url, content in _by_url(knowledge).items():
        key, fingerprint = decode_sync_marker(content.description)
        assert key == url and fingerprint


def test_documents_are_read_with_the_reader_for_their_type_and_locked_pdfs_as_their_stub():
    knowledge = FakeKnowledge()
    _sync(knowledge)

    calls = {call["name"]: call for call in knowledge.inserted}
    assert calls["SSC - Antrag.pdf"]["reader"] is PDF_READER
    assert calls["SSC - Formular.docx"]["reader"] is DOCX_READER
    assert (
        "path" not in calls["SSC - Geschuetzt.pdf"]
        and "Download unter" in calls["SSC - Geschuetzt.pdf"]["text_content"]
    )


def test_a_changed_page_is_replaced_and_nothing_else_is_touched():
    knowledge = FakeKnowledge()
    _sync(knowledge)
    old_id = _by_url(knowledge)[f"{SITE}/seite-3"].id

    pages = [
        _page("/seite-3", "Neuer Inhalt") if p["metadata"]["source_url"].endswith("/seite-3") else p for p in PAGES
    ]
    reports = _sync(knowledge, pages=pages)

    assert knowledge.removed == [old_id]
    assert knowledge.inserted[-1]["text_content"] == "Neuer Inhalt"
    assert reports[0].replaced == 1 and reports[0].unchanged == 9 and reports[1].unchanged == 3


def test_a_file_replaced_at_the_same_url_is_read_again():
    knowledge = FakeKnowledge()
    _sync(knowledge)
    old_id = _by_url(knowledge)[f"{SITE}/fileadmin/Antrag.pdf"].id

    docs = [_doc("Antrag.pdf", sha256="bbb"), *DOCS[1:]]
    reports = _sync(knowledge, docs=docs)

    assert knowledge.removed == [old_id]
    assert reports[1].replaced == 1 and reports[1].unchanged == 2


def test_a_page_removed_from_the_site_is_deleted_once_its_url_answers_404():
    knowledge = FakeKnowledge()
    _sync(knowledge)
    gone_id = _by_url(knowledge)[f"{SITE}/seite-9"].id
    checked: list[str] = []

    def gone(url: str) -> bool | None:
        checked.append(url)
        return True

    reports = _sync(knowledge, pages=PAGES[:9], is_gone=gone)

    assert checked == [f"{SITE}/seite-9"]  # only the missing item is checked
    assert knowledge.removed == [gone_id]
    assert reports[0].deleted == 1 and reports[0].ok


def test_a_page_missing_from_the_crawl_that_still_loads_is_kept():
    """Unlinked but online: its link still works, so it stays, and the run is fine."""
    knowledge = FakeKnowledge()
    _sync(knowledge)

    reports = _sync(knowledge, pages=PAGES[:9], is_gone=lambda url: False)

    assert f"{SITE}/seite-9" in _by_url(knowledge)
    assert knowledge.removed == [] and reports[0].ok


def test_a_page_that_cannot_be_checked_is_kept_and_the_run_fails():
    """A short crawl (an aborted connection on a menu page) must not delete anything."""
    knowledge = FakeKnowledge()
    _sync(knowledge)

    pages = [_page("/seite-0", "Neuer Inhalt"), *PAGES[1:9]]  # seite-0 changed, seite-9 missing
    reports = _sync(knowledge, pages=pages, is_gone=lambda url: None)

    assert f"{SITE}/seite-9" in _by_url(knowledge)
    assert reports[0].held_back == 1 and reports[0].deleted == 0
    assert reports[0].replaced == 1  # changes are still written
    assert not reports[0].ok  # and the run fails, so the kept item is visible


def test_a_renamed_section_is_cleaned_up_in_one_run():
    """Half the pages moving to new URLs (as the SSC did on 10-17 Dec 2026) is not held back
    for a human, as HeX's 20% guard would: each old URL confirms it is gone."""
    knowledge = FakeKnowledge()
    _sync(knowledge)

    renamed = [_page(f"/neu/seite-{i}") for i in range(5)] + PAGES[5:]
    reports = _sync(knowledge, pages=renamed)

    assert reports[0].deleted == 5 and reports[0].inserted == 5 and reports[0].ok
    assert not any("/seite-0" == url.removeprefix(SITE) for url in _by_url(knowledge))


def test_rows_from_the_old_startup_load_are_taken_over_once():
    """Rows stored before the sync carry no marker; their URL identifies them, and they are
    replaced once rather than duplicated."""
    legacy = [
        SimpleNamespace(
            id=f"legacy-{i}",
            name=p["name"],
            metadata=p["metadata"],
            description=None,
            status="completed",
            status_message=None,
        )
        for i, p in enumerate(PAGES)
    ]
    knowledge = FakeKnowledge(legacy)

    reports = _sync(knowledge)

    assert sorted(knowledge.removed) == sorted(c.id for c in legacy)
    assert reports[0].replaced == 10 and reports[0].inserted == 0
    assert all(decode_sync_marker(c.description)[0] for c in knowledge.contents)
    assert [r.unchanged for r in _sync(knowledge)] == [10, 3]
