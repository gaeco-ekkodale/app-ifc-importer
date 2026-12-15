# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

from sqlalchemy import Column, Integer, Sequence, String, UniqueConstraint

from src.features.base import Base


class ProjectORM(Base):
    """A building an upload can be published against, in one use case.

    Derived from the state tables (:mod:`src.features.projection.models`): a
    building is on the list while it is active in that use case. Nothing here is edited by hand; it is rebuilt with the state.

    One row per use case and building: a node belongs to no use case, and the same
    building is visible in every use case that may read it. An upload goes through
    the use case it was selected in, whose rights decide.
    """

    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("use_case_id", "building_node_id", name="uq_projects_use_case_building"),
    )

    id = Column(Integer, Sequence("project_id_seq"), primary_key=True)

    #: The use case the upload is written through.
    use_case_id = Column(String, nullable=False)

    #: The portfolio the building hangs off, as a node GUID, if it has one.
    portfolio_node_id = Column(String, nullable=True)

    #: The building code - what the client shows and what the uploaded object is
    #: filed under. A building without one falls back to its GUID.
    project_code = Column(String, nullable=False)
    building_name = Column(String, nullable=False)

    #: Classification identifier of the building node.
    building_classification = Column(String, nullable=False)

    #: The node GUID of the building, what an upload is attached to.
    building_node_id = Column(String, nullable=False)
