# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""The use cases, and the buildings an upload can be published against per use case."""
from typing import List

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from src.access_rights import READ, Caller, calling_user
from src.assigned_use_cases import AssignedUseCases, assigned_use_cases
from src.database import Database
from ..features.project.crud import get_projects
from ..features.project.schemas import Project, UseCase

router = APIRouter()
database = Database()


@router.get("/use-cases", response_model=List[UseCase])
async def read_use_cases(
    caller: Caller = Depends(calling_user),
    assigned: AssignedUseCases = Depends(assigned_use_cases),
):
    """The use cases the app is assigned to and the user may read, by name."""
    # From app for the same reason as in routes/imports.py.
    from app import use_cases

    assigned_ids = await assigned.ids()
    readable = [
        UseCase(id=use_case_id, name=use_cases.name_of(use_case_id) or use_case_id)
        for use_case_id in use_cases.ids
        if use_case_id in assigned_ids and caller.has(use_case_id, READ)
    ]
    return sorted(readable, key=lambda use_case: use_case.name.casefold())


@router.get("/projects", response_model=List[Project])
async def read_projects(
    db: AsyncSession = Depends(database.get_db),
    caller: Caller = Depends(calling_user),
    assigned: AssignedUseCases = Depends(assigned_use_cases),
):
    """Every active building, once per assigned use case it is visible in and the user may read."""
    # From app for the same reason as in routes/imports.py.
    from app import use_cases

    assigned_ids = await assigned.ids()
    return [
        Project(
            **{name: getattr(row, name) for name in Project.model_fields if name != "use_case_name"},
            use_case_name=use_cases.name_of(row.use_case_id) or row.use_case_id,
        )
        for row in await get_projects(db)
        if row.use_case_id in assigned_ids and caller.has(row.use_case_id, READ)
    ]
