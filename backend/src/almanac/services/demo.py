"""The demo dataset: order lines from UCI Online Retail II with a synthetic catalogue (see
``almanac/demo/README.md``). Loading it uploads both files through the normal upload path, so the demo
exercises exactly the validation, cleaning and storage a customer's files go through. Loading it again
returns the same uploads, because their content hashes match."""

from __future__ import annotations

import gzip
import hashlib
from functools import lru_cache
from pathlib import Path
from typing import BinaryIO, cast

from sqlalchemy.orm import Session

from almanac.db.models import Upload
from almanac.services import uploads
from almanac.services.access import OrgAccess
from almanac.storage import LocalBlobStore

DEMO_DIR = Path(__file__).resolve().parent.parent / "demo"
CATALOG_FILE = DEMO_DIR / "demo_catalog.csv"
SALES_FILE = DEMO_DIR / "online_retail_sales.csv.gz"


@lru_cache(maxsize=1)
def sales_sha256() -> bytes:
    """Content hash of the demo sales file as it is uploaded (decompressed), to recognise demo data."""
    digest = hashlib.sha256()
    with gzip.open(SALES_FILE, "rb") as sales:
        while chunk := sales.read(1024 * 1024):
            digest.update(chunk)
    return digest.digest()


def load(
    db: Session, store: LocalBlobStore, access: OrgAccess, *, max_bytes: int
) -> list[tuple[Upload, bool]]:
    """Upload the demo catalogue and sales history. Returns each upload and whether it is new.

    The catalogue goes first so that its job, which runs first, gives the SKUs their names.
    """
    uploads.authorize(db, access)
    loaded = []
    with CATALOG_FILE.open("rb") as catalog:
        loaded.append(
            uploads.create(
                db,
                store,
                access,
                kind="catalog",
                filename=CATALOG_FILE.name,
                source=catalog,
                max_bytes=max_bytes,
            )
        )
    with gzip.open(SALES_FILE, "rb") as sales:
        loaded.append(
            uploads.create(
                db,
                store,
                access,
                kind="sales",
                filename=SALES_FILE.stem,
                source=cast(BinaryIO, sales),
                max_bytes=max_bytes,
            )
        )
    return loaded
