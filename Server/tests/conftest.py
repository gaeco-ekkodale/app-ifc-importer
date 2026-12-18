# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""
Shared pytest fixtures for the IFC-Parser test suite.

Provides:
- sample_ifc_path: Path to the demo IFC file.
- parsed_ifc_parser: Session-scoped parsed IfcGraphParser instance.
- sample_ifc_node / parsed_graph_data_model: Hand-crafted test data.
- sessions / session: An in-memory SQLite database holding every table.
"""
import os
import sys
import pytest
import pytest_asyncio
from typing import Dict, Any

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

# Ensure Server/ is on sys.path for `src.*` imports.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.models.graph_data_model import GraphDataModel, Node, NodeRef, NodeRelation
from src.ifc_graph_parser import IfcGraphParser, IfcNode, IfcEdge
from src.ontology_relations import OntologyRelations, read_object_properties
from src.guideline_catalog import Guidelines
from src.kafka_settings import KafkaSettings
from src.features.base import Base
# Imported for their side effect: create_all only creates the tables whose
# modules have been imported.
from src.features.identity import models as identity_models  # noqa: F401
from src.features.project import models as project_models  # noqa: F401
from src.features.projection import models as projection_models  # noqa: F401


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
_DEMO_IFC_PATH = os.path.join(_REPO_ROOT, 'demodata', 'wall-with-opening-and-window.ifc')


@pytest.fixture(scope="session")
def sample_ifc_path() -> str:
    """Return the absolute path to the demo IFC file, skipping if missing."""
    if not os.path.isfile(_DEMO_IFC_PATH):
        pytest.skip(f"Demo IFC file not found at {_DEMO_IFC_PATH}")
    return _DEMO_IFC_PATH


# ---------------------------------------------------------------------------
# Parser (session-scoped – expensive to create)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def parsed_ifc_parser(sample_ifc_path: str) -> IfcGraphParser:
    """Parse the demo IFC file once per session and return the IfcGraphParser."""
    parser = IfcGraphParser(sample_ifc_path)
    parser.parse()
    return parser


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def sessions():
    """Sessions on an in-memory SQLite database holding every table of the service.

    One connection shared by every session, so what one commits the next sees.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    yield async_sessionmaker(bind=engine, expire_on_commit=False)

    await engine.dispose()


@pytest_asyncio.fixture
async def session(sessions):
    """One open session on the :func:`sessions` database."""
    async with sessions() as open_session:
        yield open_session


# ---------------------------------------------------------------------------
# Ontology
# ---------------------------------------------------------------------------

_IFC_CLASS = "https://identifier.buildingsmart.org/uri/buildingsmart/ifc/4.3/class/"
_GAECO = "https://gaeco.ekkodale.com/ontology/"


def relation(property_uri, subjects, objects) -> dict:
    """A relation of an ``OntologyUpserted`` the way the Ontology Service publishes one."""
    return {"Subjects": subjects, "PropertyUri": property_uri, "Objects": objects}


#: The relations of the gaeco repository's ifc4x3-gaeco-relations.ttl, cut down to the
#: classes of the demo model.
IFC_RELATIONS = [
    relation(
        f"{_GAECO}aggregates",
        [f"{_IFC_CLASS}{c}" for c in ("IfcProject", "IfcSite", "IfcBuilding")],
        [f"{_IFC_CLASS}{c}" for c in ("IfcSite", "IfcBuilding", "IfcBuildingStorey")],
    ),
    relation(
        f"{_GAECO}containsElement",
        [f"{_IFC_CLASS}IfcBuildingStorey"],
        [f"{_IFC_CLASS}{c}" for c in ("IfcWall", "IfcWindow")],
    ),
    relation(
        f"{_GAECO}hasFillingElement",
        [f"{_IFC_CLASS}{c}" for c in ("IfcWall", "IfcOpeningElement")],
        [f"{_IFC_CLASS}{c}" for c in ("IfcOpeningElement", "IfcWindow")],
    ),
]


@pytest.fixture
def ifc_ontology() -> OntologyRelations:
    """The relations the demo model needs, as a consumed ontology would provide them."""
    relations = OntologyRelations()
    relations.put("ifc", read_object_properties(IFC_RELATIONS))
    relations.mark_caught_up()
    return relations


# ---------------------------------------------------------------------------
# Guideline
# ---------------------------------------------------------------------------

IFC = "https://identifier.buildingsmart.org/uri/buildingsmart/ifc/4.3/"


def classification(code, properties) -> dict:
    """A ``ClassificationContent`` the way the Guideline Service publishes one.

    As in the IFC guideline, a property has no ``Code``: its IFC name is the
    last segment of its identifier.

    Args:
        code: The IFC class name.
        properties: ``[(property set, property name), ...]``.
    """
    return {
        "Id": code,
        "Identifier": f"{IFC}class/{code}",
        "Name": code,
        "Code": code,
        "Properties": [
            {
                "Id": f"{code}-{property_set}-{name}",
                "Identifier": f"{IFC}prop/{name}",
                "PropertySet": {"Identifier": f"pset-{property_set}", "Name": property_set},
                "Property": {
                    "Identifier": f"{IFC}prop/{name}", "Name": name,
                    "Kind": "Simple", "StorageType": "String",
                },
                "Assignment": {"Kind": "Simple"},
            }
            for property_set, name in properties
        ],
    }


_ATTRIBUTES = [("Attributes", "GlobalId"), ("Attributes", "Name"), ("Attributes", "Description")]

#: The classifications of the demo model. Only two of the wall's pset values are
#: in it, so the rest of them shows what happens to a value the guideline lacks.
IFC_CLASSIFICATIONS = [
    classification("IfcProject", _ATTRIBUTES),
    classification("IfcSite", _ATTRIBUTES),
    classification("IfcBuilding", _ATTRIBUTES),
    classification("IfcBuildingStorey", _ATTRIBUTES),
    classification(
        "IfcWall",
        _ATTRIBUTES + [("Pset_WallCommon", "IsExternal"), ("Pset_WallCommon", "LoadBearing")],
    ),
    classification("IfcOpeningElement", _ATTRIBUTES),
    classification("IfcWindow", _ATTRIBUTES),
]


@pytest.fixture
def ifc_guidelines() -> Guidelines:
    """The classes the demo model needs, as the consumed guideline events would provide them."""
    guidelines = Guidelines()
    guidelines.upsert_guideline("ifc")

    for content in IFC_CLASSIFICATIONS:
        guidelines.upsert_classification("ifc", content)

    guidelines.mark_caught_up()
    return guidelines


# ---------------------------------------------------------------------------
# Factory fixtures for quick test data
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_node() -> IfcNode:
    """Create a simple IfcNode for unit tests."""
    return IfcNode(
        id="node-001",
        global_id="GUID-001",
        ifc_type="IfcWall",
        name="Test Wall",
        properties={"GlobalId": "GUID-001", "Name": "Test Wall"},
        edges=[],
        parent_id=None,
    )


@pytest.fixture
def sample_edge() -> IfcEdge:
    """Create a simple IfcEdge for unit tests."""
    return IfcEdge(child_id="node-002", predicate="hasPart")


IFC_CLASS = "https://identifier.buildingsmart.org/uri/buildingsmart/ifc/4.3/class/"
IBPDI = "https://ibpdi.org/ontology/2.0/"


@pytest.fixture
def sample_ifc_node() -> Node:
    """A hand-crafted GraphDataModel node for unit tests."""
    return Node(
        Id="GUID-001",
        ClassificationIdentifier=f"{IFC_CLASS}IfcWall",
        Properties={f"{IFC_CLASS}IfcWall/Name": "Test Wall"},
    )


@pytest.fixture
def parsed_graph_data_model(sample_ifc_node: Node) -> GraphDataModel:
    """A small parsed-IFC model: one project containing one wall."""
    project = Node(
        Id="GUID-PROJECT",
        ClassificationIdentifier=f"{IFC_CLASS}IfcProject",
        Properties={f"{IFC_CLASS}IfcProject/Name": "Test Project"},
    )
    return GraphDataModel(
        UseCaseId="use-case-1",
        Nodes=[project, sample_ifc_node],
        Relations=[NodeRelation(
            Subject=NodeRef(Id=project.id, ClassificationIdentifier=project.classificationIdentifier),
            PropertyUri="http://purl.org/dc/terms/hasPart",
            Object=NodeRef(
                Id=sample_ifc_node.id,
                ClassificationIdentifier=sample_ifc_node.classificationIdentifier,
            ),
        )],
    )


def building_node(node_id: str, code: str, name: str) -> Node:
    """A Building node the way the platform exports one."""
    return Node(
        Id=node_id,
        ClassificationIdentifier=f"{IBPDI}Building",
        Properties={
            f"{IBPDI}Building/BuildingCode": code,
            f"{IBPDI}Building/Name": name,
        },
    )


def portfolio_node(node_id: str, name: str = "Portfolio") -> Node:
    """A Portfolio node the way the platform exports one."""
    return Node(
        Id=node_id,
        ClassificationIdentifier=f"{IBPDI}Portfolio",
        Properties={f"{IBPDI}Portfolio/Name": name},
    )


def portfolio_relation(portfolio: Node, building: Node) -> NodeRelation:
    """The relation the platform draws from a portfolio to one of its buildings."""
    return NodeRelation(
        Subject=NodeRef(Id=portfolio.id, ClassificationIdentifier=portfolio.classificationIdentifier),
        PropertyUri=f"{IBPDI}portfolioHasBuilding",
        Object=NodeRef(Id=building.id, ClassificationIdentifier=building.classificationIdentifier),
    )


#: A login that is never used: no test talks to a broker.
KAFKA = KafkaSettings("localhost:9092", "app-ifc-importer", "secret", "http://localhost/token")
