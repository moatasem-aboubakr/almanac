"""Data uploads and the demo dataset."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Any, BinaryIO

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.types import Message, Receive

from almanac.api.deps import DbDep, OrgDep, SettingsDep
from almanac.db.models import Upload
from almanac.errors import InvalidInput
from almanac.services import demo, uploads
from almanac.storage import LocalBlobStore

router = APIRouter(prefix="/api/v1/orgs/{slug}", tags=["data"])

FORM_OVERHEAD_BYTES = 64 * 1024
"""Room for multipart boundaries, part headers and the ``kind`` field on top of the file itself."""


class UploadOut(BaseModel):
    id: uuid.UUID
    kind: str
    filename: str
    status: str
    layout: str | None
    row_count: int | None
    size_bytes: int
    date_from: date | None
    date_to: date | None
    report: dict[str, Any] | None
    error: str | None
    created_at: datetime
    processed_at: datetime | None


class UploadPage(BaseModel):
    items: list[UploadOut]
    total: int
    page: int
    page_size: int


class DemoOut(BaseModel):
    uploads: list[UploadOut]


def upload_out(upload: Upload) -> UploadOut:
    return UploadOut(
        id=upload.id,
        kind=upload.kind,
        filename=upload.filename,
        status=upload.status,
        layout=upload.layout,
        row_count=upload.row_count,
        size_bytes=upload.size_bytes,
        date_from=upload.date_from,
        date_to=upload.date_to,
        report=upload.report,
        error=upload.error,
        created_at=upload.created_at,
        processed_at=upload.processed_at,
    )


def blob_store(settings: SettingsDep) -> LocalBlobStore:
    return LocalBlobStore(settings.storage_dir)


StoreDep = Annotated[LocalBlobStore, Depends(blob_store)]


class _BodyTooLarge(Exception):
    pass


def _limited(receive: Receive, limit: int) -> Receive:
    """A receive channel that fails once the request body grows past ``limit`` bytes, so an oversized or
    endless upload is cut off instead of being spooled to disk in full."""
    received = 0

    async def wrapped() -> Message:
        nonlocal received
        message = await receive()
        if message["type"] == "http.request":
            received += len(message.get("body", b""))
            if received > limit:
                raise _BodyTooLarge
        return message

    return wrapped


@dataclass(frozen=True, slots=True)
class UploadForm:
    kind: str
    filename: str | None
    file: BinaryIO


async def upload_form(
    request: Request, db: DbDep, access: OrgDep, settings: SettingsDep
) -> AsyncIterator[UploadForm]:
    """Parse the multipart body, after the caller has been authorized and rate limited.

    Declared as a dependency rather than as ``File``/``Form`` parameters, which FastAPI would read before
    checking who is asking and without a size limit.
    """
    await run_in_threadpool(uploads.authorize, db, access)
    too_large = InvalidInput(
        uploads.too_large_message(settings.max_upload_bytes),
        details={"field": "file", "max_bytes": settings.max_upload_bytes},
    )
    limit = settings.max_upload_bytes + FORM_OVERHEAD_BYTES
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise too_large
    limited = Request(request.scope, receive=_limited(request.receive, limit))
    try:
        form = await limited.form(max_files=1, max_fields=4, max_part_size=1024)
    except _BodyTooLarge:
        raise too_large from None
    except HTTPException as exc:
        raise InvalidInput(
            "Send the file as multipart/form-data with the fields 'file' and 'kind'.",
            details={"field": "file"},
        ) from exc
    try:
        file, kind = form.get("file"), form.get("kind")
        if not isinstance(file, UploadFile):
            raise InvalidInput("Attach the CSV file in the 'file' field.", details={"field": "file"})
        if not isinstance(kind, str):
            raise InvalidInput("The kind must be 'sales' or 'catalog'.", details={"field": "kind"})
        yield UploadForm(kind=kind, filename=file.filename, file=file.file)
    finally:
        await form.close()


_MULTIPART_SCHEMA = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file", "kind"],
                    "properties": {
                        "file": {"type": "string", "format": "binary", "description": "CSV file, UTF-8"},
                        "kind": {"type": "string", "enum": ["sales", "catalog"]},
                    },
                }
            }
        },
    }
}


@router.post(
    "/uploads",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=_MULTIPART_SCHEMA,
    responses={200: {"description": "The same file was uploaded before; that upload is returned"}},
)
def create_upload(
    response: Response,
    db: DbDep,
    access: OrgDep,
    settings: SettingsDep,
    store: StoreDep,
    form: Annotated[UploadForm, Depends(upload_form)],
) -> UploadOut:
    upload, created = uploads.create(
        db,
        store,
        access,
        kind=form.kind,
        filename=form.filename,
        source=form.file,
        max_bytes=settings.max_upload_bytes,
    )
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return upload_out(upload)


@router.get("/uploads")
def list_uploads(
    db: DbDep,
    access: OrgDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> UploadPage:
    items, total = uploads.list_page(db, access, page=page, page_size=page_size)
    return UploadPage(items=[upload_out(u) for u in items], total=total, page=page, page_size=page_size)


@router.get("/uploads/{upload_id}")
def get_upload(upload_id: uuid.UUID, db: DbDep, access: OrgDep) -> UploadOut:
    return upload_out(uploads.get(db, access, upload_id))


@router.post(
    "/demo",
    status_code=status.HTTP_201_CREATED,
    responses={200: {"description": "The demo dataset was loaded before; its uploads are returned"}},
)
def load_demo(
    response: Response, db: DbDep, access: OrgDep, settings: SettingsDep, store: StoreDep
) -> DemoOut:
    loaded = demo.load(db, store, access, max_bytes=settings.max_upload_bytes)
    db.commit()
    if not any(created for _, created in loaded):
        response.status_code = status.HTTP_200_OK
    return DemoOut(uploads=[upload_out(upload) for upload, _ in loaded])
