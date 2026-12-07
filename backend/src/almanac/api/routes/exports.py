"""Export of all of an organization's data."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from almanac.api.deps import DbDep, OrgDep
from almanac.services import exports

router = APIRouter(prefix="/api/v1", tags=["data rights"])


@router.get("/orgs/{slug}/export", response_class=StreamingResponse)
def export_org(db: DbDep, access: OrgDep) -> StreamingResponse:
    """A ZIP archive of the organization's data as CSV files, streamed while it is produced."""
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
