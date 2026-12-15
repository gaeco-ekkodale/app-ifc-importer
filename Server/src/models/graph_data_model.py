# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

###############################################################################
# GraphDataModel Schemas
###############################################################################
"""What the parser produces, before any of it leaves this service.

Nodes with their property values and an explicit list of relations between them,
carrying identifiers into the guidelines and ontologies every service already
holds rather than copies of them.

This is no longer the wire format. It used to be the message the platform
exchanged, with a node identified by use case + classification + source
identifier; the event contract replaced that with one entity per message and a
platform-wide GUID per node. So this stays inside:
:mod:`src.import_delivery` gives every node here a GUID and turns the model into
one ``node.upserted`` per node and one ``relation.upserted`` per edge.

Within it an element is still named by its IFC GlobalId, which is what
``delivered_nodes`` maps to that GUID.
"""
from pydantic import BaseModel, Field, ConfigDict
from typing import Dict, List


class Node(BaseModel):
    """One node of a :class:`GraphDataModel`."""
    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(
        ..., alias="Id",
        description="Identifier of the node within its classification and use case - the value "
                    "the producing system knows it by, such as an IFC GlobalId.",
    )
    classificationIdentifier: str = Field(
        ..., alias="ClassificationIdentifier",
        description="Identifier of the classification the node is an instance of, as a class URI.",
    )
    properties: Dict[str, str] = Field(
        default_factory=dict, alias="Properties",
        description="Property values keyed by the property's identifier, not by its name.",
    )


class NodeRef(BaseModel):
    """A reference to a node of the same :class:`GraphDataModel`."""
    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(..., alias="Id")
    classificationIdentifier: str = Field(..., alias="ClassificationIdentifier")


class NodeRelation(BaseModel):
    """One relation between two nodes of a :class:`GraphDataModel`."""
    model_config = ConfigDict(populate_by_name=True)

    subject: NodeRef = Field(..., alias="Subject")
    propertyUri: str = Field(
        ..., alias="PropertyUri",
        description="The ontology object property expressing the relation, as its full URI.",
    )
    object: NodeRef = Field(..., alias="Object")


class GraphDataModel(BaseModel):
    """The change event exchanged over Kafka."""
    model_config = ConfigDict(populate_by_name=True)

    useCaseId: str = Field(..., alias="UseCaseId")
    nodes: List[Node] = Field(default_factory=list, alias="Nodes")
    relations: List[NodeRelation] = Field(default_factory=list, alias="Relations")

    def node_ref(self, node: Node) -> NodeRef:
        """The reference a relation end pointing at *node* carries."""
        return NodeRef(
            Id=node.id,
            ClassificationIdentifier=node.classificationIdentifier,
        )
