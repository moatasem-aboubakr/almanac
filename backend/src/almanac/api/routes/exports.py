"""Export of all of an organization's data."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from almanac.api.deps import DbDep, OrgDep
from almanac.services import exports

router = APIRouter(prefix="/api/v1", tags=["data rights"])


@router.post("/orgs/{slug}/export", response_class=StreamingResponse)
def export_org(db: DbDep, access: OrgDep) -> StreamingResponse:
    """A ZIP archive of the organization's data as CSV files, streamed while it is produced.

    A POST, so it needs the CSRF header: starting an export uses up the hourly quota and is audited, so
    another site must not be able to trigger it with a link."""
    info = exports.start(db, access)
    db.commit()
    return StreamingResponse(
        exports.stream_archive(info.org_id),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{info.filename}"',
            "Cache-Control": "no-store",
        },
    )
