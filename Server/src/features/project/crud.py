# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

from typing import Collection, Iterable, List, Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import ProjectORM
from .schemas import ProjectCreate


async def get_projects(db: AsyncSession) -> List[ProjectORM]:
    result = await db.execute(
        select(ProjectORM).order_by(ProjectORM.project_code, ProjectORM.use_case_id)
    )
    return list(result.scalars().all())


class AmbiguousBuildingCode(ValueError):
    """More than one building carries the code that was asked for."""


async def get_project_by_code(
    db: AsyncSession, project_code: str, use_case_ids: Optional[Collection[str]] = None
) -> Optional[ProjectORM]:
    """The building with this code, or ``None``; only in *use_case_ids* when given.

    Building codes are not unique, and a building is listed once per use case.
    Rather than returning whichever row comes back first, an ambiguous code is
    refused: the caller has to name the building by its node GUID and use case.

    Raises:
        AmbiguousBuildingCode: More than one row carries the code.
    """
    query = select(ProjectORM).where(ProjectORM.project_code == project_code)
    if use_case_ids is not None:
        query = query.where(ProjectORM.use_case_id.in_(list(use_case_ids)))
    matches = (await db.execute(query)).scalars().all()

    if len(matches) > 1:
        raise AmbiguousBuildingCode(
            f"Building code '{project_code}' is carried by {len(matches)} buildings; "
            "the building has to be named by its node id and use case."
        )

    return matches[0] if matches else None


async def get_project_by_node(
    db: AsyncSession,
    building_node_id: str,
    use_case_id: Optional[str] = None,
    use_case_ids: Optional[Collection[str]] = None,
) -> Optional[ProjectORM]:
    """The building in one use case; without a use case, the only one, or ``None``.

    Only in *use_case_ids* when given.

    Raises:
        AmbiguousBuildingCode: No use case named and the building is in several.
    """
    query = select(ProjectORM).where(ProjectORM.building_node_id == building_node_id)
    if use_case_id:
        query = query.where(ProjectORM.use_case_id == use_case_id)
    if use_case_ids is not None:
        query = query.where(ProjectORM.use_case_id.in_(list(use_case_ids)))

    matches = (await db.execute(query)).scalars().all()
    if len(matches) > 1:
        raise AmbiguousBuildingCode(
            f"Building {building_node_id} is in {len(matches)} use cases; name the use case."
        )
    return matches[0] if matches else None


async def replace_projects(db: AsyncSession, use_case_id: str, projects: Iterable[ProjectCreate]) -> None:
    """Make the list of one use case exactly *projects*. Does not commit."""
    wanted = {project.building_node_id: project for project in projects}
    existing = {
        row.building_node_id: row
        for row in (await db.execute(
            select(ProjectORM).where(ProjectORM.use_case_id == use_case_id)
        )).scalars()
    }

    for building_node_id, row in existing.items():
        if building_node_id not in wanted:
            await db.delete(row)

    for building_node_id, project in wanted.items():
        row = existing.get(building_node_id)
        if row is None:
            db.add(ProjectORM(**project.model_dump()))
        else:
            for name, value in project.model_dump().items():
                setattr(row, name, value)


async def delete_projects_of(db: AsyncSession, use_case_id: str) -> None:
    """Take every building of a use case off the list. Does not commit."""
    await db.execute(delete(ProjectORM).where(ProjectORM.use_case_id == use_case_id))
