"""Unified CLI entrypoint for ELAKPI corpus synchronization (initial load & incremental)."""

from __future__ import annotations

import argparse
import logging

from server.config import get_settings
from server.corpus_sync.sync_service import run_corpus_sync
from server.logging_config import configure_logging

logger = logging.getLogger(__name__)

DEFAULT_TYPES = (
    "bachelor thesis,master thesis,thesis,article,conference,proceedings,abstract,autoreferat"
)


def main() -> None:
    """Parse CLI arguments and execute unified corpus synchronization."""
    parser = argparse.ArgumentParser(
        description="Synchronize local plagiarism corpus from ELAKPI DSpace REST API."
    )
    parser.add_argument(
        "--mode",
        choices=["incremental", "full"],
        default="incremental",
        help="incremental (default) skips unchanged documents; full re-indexes all.",
    )
    parser.add_argument("--year-from", type=int, default=2022, help="Start publication year.")
    parser.add_argument("--year-to", type=int, default=2026, help="End publication year.")
    parser.add_argument("--lang", default="uk", help="Language code (dc.language.iso) or 'any'.")
    parser.add_argument("--types", default=DEFAULT_TYPES, help="Comma-separated dc.type filters.")
    parser.add_argument("--limit", type=int, default=None, help="Max items to process.")
    parser.add_argument("--max-indexed", type=int, default=None, help="Max new docs to index.")
    parser.add_argument("--query", type=str, default=None, help="DSpace Discovery search query.")
    parser.add_argument(
        "--url",
        action="append",
        default=None,
        help="Sync specific ELAKPI item URL(s), handle(s), or UUID(s).",
    )
    parser.add_argument("--page-size", type=int, default=None, help="Items per DSpace API page.")
    parser.add_argument(
        "--resume",
        action="store_true",
        default=True,
        help="Resume from saved PostgreSQL page checkpoint (enabled by default).",
    )
    parser.add_argument(
        "--reset-checkpoint",
        action="store_true",
        help="Reset saved page checkpoint to 0.",
    )
    parser.add_argument(
        "--check-unavailable",
        action="store_true",
        help="Verify whether previously indexed documents are still available in ELAKPI.",
    )
    args = parser.parse_args()

    settings = get_settings()
    configure_logging(settings.log_level)
    types = [t.strip().lower() for t in args.types.split(",") if t.strip()]

    logger.info(
        "Starting ELAKPI corpus sync (mode=%s, years=%s-%s, lang=%s)",
        args.mode,
        args.year_from,
        args.year_to,
        args.lang,
    )
    summary = run_corpus_sync(
        mode=args.mode,
        limit=args.limit,
        max_indexed=args.max_indexed,
        query=args.query,
        urls=args.url,
        page_size=args.page_size,
        check_unavailable=args.check_unavailable,
        use_checkpoint=args.resume and not args.url and not args.query,
        reset_checkpoint=args.reset_checkpoint,
        year_from=args.year_from if not args.url else None,
        year_to=args.year_to if not args.url else None,
        lang=args.lang if not args.url else None,
        types=types if not args.url else None,
        settings=settings,
    )
    logger.info("Corpus sync finished: %s", summary)


if __name__ == "__main__":
    main()
