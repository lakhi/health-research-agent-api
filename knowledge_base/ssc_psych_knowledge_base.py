import logging
from pathlib import Path
from typing import IO, Any, List, Optional, Union

from agno.db.postgres import PostgresDb
from agno.knowledge import Knowledge
from agno.knowledge.chunking.semantic import SemanticChunking
from agno.knowledge.document.base import Document
from agno.knowledge.reader.docx_reader import DocxReader
from agno.knowledge.reader.pdf_reader import PDFReader
from agno.vectordb.pgvector import PgVector, SearchType

from db.session import get_db_url_cached
from knowledge_base import get_azure_embedder
from knowledge_base.rerankers import get_azure_reranker, get_search_max_results
from knowledge_base.vector_store import create_vector_engine

logger = logging.getLogger(__name__)


def get_ssc_psych_knowledge() -> Knowledge:
    """Create the Knowledge object for SSC Psychologie with PgVector semantic search.

    The ``ssc-psych-knowledge-sync`` job (scripts/sync_ssc_psych_knowledge.py) fills it; the API
    only searches it. No HNSW index: about a thousand chunks are searched exactly in milliseconds,
    and an index plus a metadata filter returned zero rows before (pgvector post-filtering).
    """
    db_url = get_db_url_cached()
    # None unless the Azure rerank endpoint is configured, in which case we over-fetch
    # candidates for the reranker to cut back down — agno reranks after LIMIT, so
    # without the wider pool it could only reorder what the model already sees.
    reranker = get_azure_reranker()

    return Knowledge(
        name="SSC Psychologie Knowledge",
        max_results=get_search_max_results(reranker),
        vector_db=PgVector(
            # db_url is still passed so agno derives the same vector-db id from it; the engine is
            # what connects, and it replaces pooled connections Azure dropped while idle.
            db_url=db_url,
            db_engine=create_vector_engine(db_url),
            # SearchType.vector, not hybrid: agno's hybrid_search full-scans the
            # table on every query (no WHERE clause, ts_rank_cd computed for all
            # rows) — see the same switch in hex_gig_knowledge_base.py (#42).
            search_type=SearchType.vector,
            table_name="ssc_psych_embeddings",
            # Batched for the sync job's ingestion; a search embeds one query either way.
            embedder=get_azure_embedder(enable_batch=True),
            reranker=reranker,
        ),
        contents_db=_get_ssc_psych_contents_db(),
    )


def _get_ssc_psych_contents_db():
    db_url = get_db_url_cached()
    return PostgresDb(
        db_url=db_url,
        id="ssc_psych_contents",
        knowledge_table="ssc_psych_contents",
    )


def _drop_blank_documents(documents: List[Document]) -> List[Document]:
    """Blank documents (image-only pages, empty chunks) 400 against the Azure
    embedder and would land in the vector table without embeddings."""
    return [doc for doc in documents if doc.content and doc.content.strip()]


class NonEmptyPDFReader(PDFReader):
    """PDFReader that drops blank documents before they reach the embedder."""

    def read(
        self,
        pdf: Union[str, Path, IO[Any], None] = None,
        name: Optional[str] = None,
        password: Optional[str] = None,
    ) -> List[Document]:
        return _drop_blank_documents(super().read(pdf=pdf, name=name, password=password))

    async def async_read(
        self,
        pdf: Union[str, Path, IO[Any], None] = None,
        name: Optional[str] = None,
        password: Optional[str] = None,
    ) -> List[Document]:
        return _drop_blank_documents(await super().async_read(pdf=pdf, name=name, password=password))


class NonEmptyDocxReader(DocxReader):
    """DocxReader that drops blank documents before they reach the embedder."""

    # agno's own DocxReader narrows Reader.read/async_read (obj: Any, password: ...) down to
    # (file: Path | IO[Any]), so mypy reports the LSP violation against Reader. These signatures
    # match DocxReader exactly; the mismatch is upstream, not ours.
    def read(self, file: Union[Path, IO[Any]], name: Optional[str] = None) -> List[Document]:  # type: ignore[override]
        return _drop_blank_documents(super().read(file, name=name))

    async def async_read(  # type: ignore[override]
        self, file: Union[Path, IO[Any]], name: Optional[str] = None
    ) -> List[Document]:
        return _drop_blank_documents(await super().async_read(file, name=name))


def get_ssc_psych_pdf_reader() -> PDFReader:
    """The reader for the SSC's PDFs: regulations and curricula run to dozens of pages, so they are
    chunked semantically with a local model rather than the Azure embedder."""
    return NonEmptyPDFReader(
        chunking_strategy=SemanticChunking(
            embedder="minishlab/potion-base-32M",
            chunk_size=2000,
            similarity_threshold=0.5,
            similarity_window=3,
        )
    )


def get_ssc_psych_docx_reader() -> DocxReader:
    """The reader for the SSC's Word forms; the default chunking suits short, structured forms."""
    return NonEmptyDocxReader()
