# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""The mapping table the target architecture leaves with the source domain.

The platform standardises the identifier and nothing else: a node is a GUID
everywhere outside this service, and the fact that it is called
``2O2Fr$t4X7Zf8NOew3FLKU`` in an IFC file lives here and only here. That is
deliberate - a central index of every source system's identifiers would make
whoever holds it the master data hub, and every new source system would write
its ID scheme into the core.

The cost of that choice is also real and sits here: this table is the only thing
that knows which GUID an IFC GlobalId belongs to. Lose it, and the next upload of
the same file creates a second copy of every element in the graph.
"""
from sqlalchemy import Column, DateTime, ForeignKey, String, UniqueConstraint

from src.features.base import Base, utc_now


class ImportSourceORM(Base):
    """One uploaded IFC file, as a thing rather than as an action.

    An upload is a resource with an ID of its own, and the file name is an
    attribute of it that may change when it is replaced - the same shape the
    Ontology Service uses. That is what makes "replace this upload" a different
    request from "add another one", which is the whole basis of the diff: without
    an identity for the file there is nothing to compare a new version against.
    """

    __tablename__ = "import_sources"
    __table_args__ = (
        # The handle the upload flow finds an upload by: a file name, under one
        # discipline of one building. Two rows with the same handle would make
        # "publish modell.ifc again" pick one of them at random and diff against
        # the wrong delivery - and with lookup-then-insert, two publishes of a new
        # file racing each other create exactly that. The constraint is what
        # turns the race into a conflict the second one can recover from.
        UniqueConstraint(
            "use_case_id", "building_node_id", "trade", "file_name",
            name="uq_import_sources_scope",
        ),
    )

    #: A GUID this service assigns. Not the file name: a file can be replaced by
    #: one that is called something else and still be the same upload.
    id = Column(String, primary_key=True)

    use_case_id = Column(String, nullable=False)

    #: What the file was called the last time it was uploaded. An attribute, and
    #: shown to the user, but nothing is identified by it.
    file_name = Column(String, nullable=False)

    #: The building the model was attached to, so a replacement goes back to the
    #: same one without the user having to pick it again.
    building_node_id = Column(String, nullable=False)

    #: The discipline the model was uploaded under - the tab the user was on.
    #: Part of what identifies an upload, not just a label on it: an architecture
    #: model and a structural model of the same building are two models, and they
    #: are allowed to be called the same thing. Keying without it would make
    #: publishing modell.ifc under Statik silently replace the one under
    #: Architektur.
    trade = Column(String, nullable=False, default="", server_default="")

    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


class DeliveredNodeORM(Base):
    """One node this service delivered, and the GUID the platform knows it by."""

    __tablename__ = "delivered_nodes"
    __table_args__ = (
        # Scoped to one building and one discipline, not to the whole use case.
        # A GlobalId is unique inside the file that carries it and nowhere else:
        # the same model uploaded against a second building has the same
        # GlobalIds throughout, and a use-case-wide key made those rows change
        # hands instead of creating the second building's nodes - the upload
        # published the first building's GUIDs again and appeared to do nothing.
        #
        # Still not per file, though: two models under the same building and
        # discipline - a shell and a fit-out exported from one authoring model -
        # describe the same elements, and keying per file would give each of them
        # its own GUID and the graph two copies.
        UniqueConstraint(
            "use_case_id", "building_node_id", "trade",
            "classification_identifier", "source_id",
            name="uq_delivered_nodes_identity",
        ),
    )

    id = Column(String, primary_key=True)

    use_case_id = Column(String, nullable=False)

    #: The class URI of the node. Part of the identity because one IFC GlobalId
    #: names exactly one element, but the same identifier space is shared with
    #: whatever else this service may deliver later.
    classification_identifier = Column(String, nullable=False)

    #: What the source system calls it - the IFC GlobalId. Unique within the file
    #: that carries it, which is why the scope below is part of the key.
    source_id = Column(String, nullable=False)

    #: The building the node was delivered against, and the discipline it was
    #: delivered under. Denormalized from the import source because they scope the
    #: identity: the same element in two buildings is two nodes.
    building_node_id = Column(String, nullable=False, default="", server_default="")

    trade = Column(String, nullable=False, default="", server_default="")

    #: The platform-wide node GUID. Assigned once, on first contact, and never
    #: derived from :attr:`source_id`: a derived ID would silently collide with
    #: another system that happened to use the same scheme.
    node_id = Column(String, nullable=False)

    # Which uploads deliver this node is not an attribute of it but a table of
    # its own, :class:`DeliveredNodeSourceORM`: the identity is shared across
    # every file of one building and discipline on purpose, so the IfcProject,
    # the site, the building and its storeys are delivered by all of them at once.

    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


class DeliveredNodeSourceORM(Base):
    """That one upload delivers one node.

    A node has as many of these as there are files in its scope that carry it.
    It used to have a single owner, overwritten by whichever upload ran last:
    removing that upload then withdrew the storeys and the IfcProject every other
    model of the building still hung off, and the upload that had delivered them
    first no longer knew it had. With a row per upload the node is withdrawn only
    once the last one that carries it lets go.
    """

    __tablename__ = "delivered_node_sources"

    delivered_node_id = Column(
        String, ForeignKey("delivered_nodes.id", ondelete="CASCADE"), primary_key=True
    )

    import_source_id = Column(
        String, ForeignKey("import_sources.id", ondelete="CASCADE"), primary_key=True
    )


class DeliveredRelationORM(Base):
    """One edge an upload asserted the last time it ran.

    Kept for the same reason as the nodes: a replacement is a diff, and an edge
    that is no longer in the file cannot be withdrawn if nothing remembers it was
    ever sent. Stated in GUIDs rather than GlobalIds because that is what the
    graph knows it by - and because one end of the edge to the building is a node
    this service never assigned.

    Per upload, not per edge, for the same reason nodes are: two models of one
    building can assert the same edge between the nodes they share, and it stays
    until neither of them does.
    """

    __tablename__ = "delivered_relations"

    # The whole row is the key: an edge has no state beyond existing, so the
    # triple and the upload asserting it are all there is to it.
    import_source_id = Column(
        String, ForeignKey("import_sources.id", ondelete="CASCADE"), primary_key=True
    )

    subject_node_id = Column(String, primary_key=True)

    property_uri = Column(String, primary_key=True)

    object_node_id = Column(String, primary_key=True)
