# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""What this service keeps of the state topics, and how far it has read them.

The state topic of a use case holds one node or relation per key, in no order
between keys: a building, its portfolio and the edge between them arrive
separately. The pieces are stored as they come, per use case, and the building
list (:class:`~src.features.project.models.ProjectORM`) is derived from them.

Only buildings and portfolios are kept as nodes - the classifications an upload
has to name. Relations are kept whatever their ends, because an edge may arrive
before either of them.

Every row carries the generation of the read that wrote it. A rebuild reads the
topic again under a new generation and deletes the older rows at its end, so the
data stays readable meanwhile (core-event-router ``docs/developer/06-contract.md``, rule 8).
"""
from sqlalchemy import JSON, BigInteger, Boolean, Column, Index, Integer, String

from src.features.base import Base


class StateNodeORM(Base):
    """An active building or portfolio of one use case."""

    __tablename__ = "state_nodes"

    use_case_id = Column(String, primary_key=True)
    node_id = Column(String, primary_key=True)
    classification = Column(String, nullable=False)
    #: The values the use case may read, keyed by property identifier.
    values = Column(JSON, nullable=False, default=dict)
    generation = Column(Integer, nullable=False)


class StateRelationORM(Base):
    """A relation of one use case."""

    __tablename__ = "state_relations"
    __table_args__ = (
        Index("ix_state_relations_object", "use_case_id", "object_id"),
    )

    use_case_id = Column(String, primary_key=True)
    subject_id = Column(String, primary_key=True)
    predicate = Column(String, primary_key=True)
    object_id = Column(String, primary_key=True)
    generation = Column(Integer, nullable=False)


class StateCheckpointORM(Base):
    """How far the state topic of one use case has been read, saved with the data.

    Attributes:
        next_offset: The offset of the next message to read.
        topic_id: The topic's id when it was read: a topic recreated under the same
            name has another one, and is rebuilt.
        generation: The generation rows of this read are written with.
        rebuilding: A rebuild is under way; it resumes at ``next_offset``.
    """

    __tablename__ = "state_checkpoints"

    topic = Column(String, primary_key=True)
    next_offset = Column(BigInteger, nullable=False)
    topic_id = Column(String, nullable=False)
    generation = Column(Integer, nullable=False)
    rebuilding = Column(Boolean, nullable=False)
