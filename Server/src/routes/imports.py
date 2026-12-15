# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Addressing an upload as a thing: listing what has been published, its file, and taking one back."""
import asyncio
import logging
from urllib.parse import quote
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from src.access_rights import READ, WRITE, Caller, calling_user
from src.assigned_use_cases import AssignedUseCases, assigned_use_cases
from src.database import Database
from src.file_reference import file_reference_key
from src.features.identity.crud import (
    delete_import_source,
    delivered_by,
    get_import_source,
    get_import_sources,
)

router = APIRouter()
logger = logging.getLogger(__name__)
database = Database()


class ImportSource(BaseModel):
    """One published IFC model."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    use_case_id: str
    file_name: str
    building_node_id: str
    trade: str = ""
    updated_at: Optional[datetime] = None
    #: The upload's file reference in the graph (``mont:IfcFileResource``), if it has one.
    file_node_id: Optional[str] = None


class WithdrawalSummary(BaseModel):
    """What removing an upload took out of the graph."""

    import_source_id: str
    file_name: str
    withdrawn_node_count: int


async def _source_with_right(db: AsyncSession, import_source_id: str, caller: Caller, right: str):
    """The upload, if it exists (404) and the user has *right* in its use case (403)."""
    source = await get_import_source(db, import_source_id)
    if source is None:
        raise HTTPException(status_code=404, detail=f"Upload {import_source_id} not found")
    caller.require(source.use_case_id, right)
    return source


@router.get("/imports", response_model=List[ImportSource])
async def read_imports(
    use_case_id: str = Query(..., description="The use case whose uploads to list."),
    building_node_id: Optional[str] = Query(
        None, description="Narrows the list to the models published against one building."
    ),
    trade: Optional[str] = Query(
        None, description="Narrows the list to the models uploaded under one discipline."
    ),
    db: AsyncSession = Depends(database.get_db),
    caller: Caller = Depends(calling_user),
):
    """The IFC models published into one use case; needs the read right there.

    Narrowed to a building and a discipline when asked, which is what the client
    shows: the models of the building that is selected, under the tab that is
    open.
    """
    caller.require(use_case_id, READ)
    listed = []
    for source in await get_import_sources(db, use_case_id, building_node_id, trade):
        reference = file_reference_key(source.id)
        file_node_id = next((
            node.node_id for node in await delivered_by(db, source.id)
            if (node.classification_identifier, node.source_id) == tuple(reference)
        ), None)
        listed.append(ImportSource.model_validate(source).model_copy(update={"file_node_id": file_node_id}))
    return listed


@router.get("/imports/{import_source_id}/nodes", response_model=int)
async def count_delivered_nodes(
    import_source_id: str,
    db: AsyncSession = Depends(database.get_db),
    caller: Caller = Depends(calling_user),
):
    """How many nodes this upload currently has in the graph."""
    await _source_with_right(db, import_source_id, caller, READ)

    return len(await delivered_by(db, import_source_id))


@router.get(
    "/imports/{import_source_id}/file",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/x-step": {}}}, 404: {}},
)
async def read_import_file(
    import_source_id: str,
    db: AsyncSession = Depends(database.get_db),
    caller: Caller = Depends(calling_user),
):
    """The current version of the upload's IFC file, streamed from the object store."""
    # From app for the same reason as in remove_import below.
    from app import ifc_archive

    source = await _source_with_right(db, import_source_id, caller, READ)

    stored = await ifc_archive.latest(
        import_source_id=import_source_id,
        use_case_id=source.use_case_id,
        building_node_id=source.building_node_id,
    )
    if stored is None:
        raise HTTPException(status_code=404, detail=f"Upload {import_source_id} has no stored file")

    response = await asyncio.to_thread(
        lambda: ifc_archive.s3.get_object(Bucket=stored.bucket, Key=stored.object_key)
    )
    body = response["Body"]

    def chunks():
        try:
            yield from body.iter_chunks(chunk_size=1024 * 1024)
        finally:
            body.close()

    return StreamingResponse(
        chunks(),
        media_type="application/x-step",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(source.file_name)}",
            "ETag": f'"{stored.etag}"',
        },
    )


@router.delete("/imports/{import_source_id}", response_model=WithdrawalSummary)
async def remove_import(
    import_source_id: str,
    db: AsyncSession = Depends(database.get_db),
    caller: Caller = Depends(calling_user),
    assigned: AssignedUseCases = Depends(assigned_use_cases),
):
    """Withdraw everything an upload delivered, then forget the upload.

    The explicit "this model is not part of the building any more". A replacement
    withdraws only what fell out of the file; this withdraws all of it.

    The nodes go first and the upload row second: the other order would leave
    nodes in the graph that nothing here can name any more.
    """
    # Imported here rather than at module scope: the delivery service is built in
    # app.py with the writer it sends through, and importing app from a route
    # module would close an import cycle.
    from app import delivery, ifc_archive
    from src.ifc_file_archive import IfcFileArchiveError

    source = await _source_with_right(db, import_source_id, caller, WRITE)
    await assigned.require(source.use_case_id)

    withdrawn = await delivery.withdraw_all(db, source.use_case_id, import_source_id)

    # The archived model goes with the upload; consumers drop what they built from it.
    try:
        await ifc_archive.withdraw(
            import_source_id=import_source_id,
            use_case_id=source.use_case_id,
            building_node_id=source.building_node_id,
        )
    except IfcFileArchiveError as archive_error:
        # The upload stays, so the DELETE can be repeated: an empty snapshot can be sent
        # again, and the announcement is retried.
        logger.error(
            "Withdrew upload %s, but could not announce it: %s", import_source_id, archive_error
        )
        raise HTTPException(
            status_code=503,
            detail=f"Upload {import_source_id} was withdrawn from the graph, but the model "
            "withdrawal could not be announced. Retry the removal.",
        ) from archive_error

    await delete_import_source(db, import_source_id)

    return WithdrawalSummary(
        import_source_id=import_source_id,
        file_name=source.file_name,
        withdrawn_node_count=withdrawn,
    )
