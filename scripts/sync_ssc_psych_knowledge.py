"""Entrypoint for the SSC Psychologie knowledge sync Container Apps Job (daily, and on demand) (#51).

Crawls the SSC website once and brings the knowledge base in step with it: new pages and files are
inserted, changed ones replaced, removed ones deleted (see knowledge_base/ssc_psych_sync.py). This
is the only writer of the SSC knowledge tables; the API never loads knowledge.

The run exits non-zero if the crawl failed, an item could not be written, a document did not finish
ingesting, or deletions were held back, so the job execution shows as Failed in Azure.

Usage (from the repository root, which is the image's working directory, /app):
    python -m scripts.sync_ssc_psych_knowledge

Run as a module so the repository root is on sys.path. Locally, against the compose pgvector:
    docker compose run --rm api python -m scripts.sync_ssc_psych_knowledge
"""

import asyncio
import logging
import sys
import time

from dotenv import load_dotenv

# Before the project imports: db.session reads the database URL at import time. Locally the
# settings live in .env; Azure injects them as environment variables and has no .env, so this is
# a no-op there. Existing variables win, so `docker compose run -e ...` overrides still apply.
load_dotenv()

from knowledge_base import get_azure_embedder  # noqa: E402
from knowledge_base.ssc_psych_knowledge_base import (  # noqa: E402
    get_ssc_psych_docx_reader,
    get_ssc_psych_knowledge,
    get_ssc_psych_pdf_reader,
)
from knowledge_base.ssc_psych_sync import sync_ssc_site  # noqa: E402
from services.ssc_web_scraper import crawl_ssc_site  # noqa: E402

logger = logging.getLogger("ssc_psych_knowledge_sync")


async def _main() -> int:
    started = time.monotonic()

    # Fail fast with a clear message rather than marking every document failed one by one.
    if not get_azure_embedder().get_embedding("test"):
        logger.error("Azure embedder returned no embedding; aborting the sync")
        return 1

    # Before anything is stored or compared: a crawl that finds no pages raises, and nothing changes.
    crawl = await asyncio.to_thread(crawl_ssc_site)
    reports = await sync_ssc_site(
        get_ssc_psych_knowledge(), crawl, get_ssc_psych_pdf_reader(), get_ssc_psych_docx_reader()
    )

    for report in reports:
        logger.info(report.summary())
    logger.info("Knowledge sync finished in %.1fs", time.monotonic() - started)
    return 0 if all(report.ok for report in reports) else 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        sys.exit(asyncio.run(_main()))
    except Exception:
        logger.exception("SSC knowledge sync failed")
        sys.exit(1)
