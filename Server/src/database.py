# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.ext.asyncio  import async_sessionmaker
from dotenv import load_dotenv
from src.features.base import Base
from src.features.project.models import ProjectORM
# Imported for their side effect: a table is only created if its module has been
# imported, so leaving these out would silently give the service no identity
# mapping, no state to derive the building list from, and no read position for
# the state reader to resume from.
from src.features.identity import models as identity_models  # noqa: F401
from src.features.projection import models as projection_models  # noqa: F401
import os
import logging

# Load .env only in local development
if os.getenv("ENV", "development") == "development":
    load_dotenv("../../_docker/.env") # TODO: add path to load environment variables

# Read from environment variables (or fallback to .env)
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_NAME = os.getenv("DB_NAME", "ifc-uploader-db")
DB_USER = os.getenv("DB_USER", "dummy")
DB_PASSWORD = os.getenv("DB_PASSWORD", "dummy")

DATABASE_URL = f"postgresql+asyncpg://{DB_USER}:{DB_PASSWORD}@{DB_HOST}/{DB_NAME}"
logging.basicConfig(level=logging.INFO)
logging.info(f"Connecting to database {DB_NAME} at {DB_HOST} with user {DB_USER}")

engine = create_async_engine(
    DATABASE_URL, 
    echo=False, 
    future=True,
    pool_pre_ping=True,  # Verify connections before using them
    pool_recycle=3600,   # Recycle connections every hour
)
AsyncSessionLocal = async_sessionmaker(bind=engine, expire_on_commit=False)

#: Tables of an older shape of the building list. Derived from Kafka only, so they
#: are dropped and the state topics read again.
_OUTDATED_TABLES = ("projected_nodes", "projected_relations", "consumer_checkpoints")

_PROJECT_CONSTRAINT = "uq_projects_use_case_building"


class Database:
    def __init__(self):
        self._conn = None

    async def connect(self):
        """Establish a connection to the database."""
        self._conn = await engine.connect()

    async def create_tables(self):
        """Create the tables of the models; drop derived tables of an older shape first."""
        async with engine.begin() as conn:
            await self._drop_outdated_projection(conn)
            await conn.run_sync(Base.metadata.create_all)
        logging.info("Tables created successfully!")

    @staticmethod
    async def _drop_outdated_projection(conn):
        """Drop the building list and its sources when they have an older shape.

        They hold nothing that is not on the state topics, which are read again.
        """
        if conn.dialect.name != "postgresql":
            return

        existing = {row[0] for row in await conn.execute(text(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()"
        ))}
        outdated = [table for table in _OUTDATED_TABLES if table in existing]

        if ProjectORM.__tablename__ in existing:
            found = await conn.execute(text(
                "SELECT 1 FROM information_schema.table_constraints "
                "WHERE table_name = :table AND constraint_name = :name"
            ), {"table": ProjectORM.__tablename__, "name": _PROJECT_CONSTRAINT})
            if found.first() is None:
                outdated.append(ProjectORM.__tablename__)

            # A list that needed a portfolio per building: derived again from a fresh read.
            portfolio_required = await conn.execute(text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = :table AND column_name = 'portfolio_node_id' AND is_nullable = 'NO'"
            ), {"table": ProjectORM.__tablename__})
            if portfolio_required.first() is not None:
                if ProjectORM.__tablename__ not in outdated:
                    outdated.append(ProjectORM.__tablename__)
                if "state_checkpoints" in existing:
                    outdated.append("state_checkpoints")

        for table in outdated:
            logging.warning("Dropping %s: it has an older shape and is read again from Kafka.", table)
            await conn.execute(text(f'DROP TABLE "{table}"'))

    async def close(self):
        """Close the connection."""
        await self._conn.close()

    async def get_db(self):
        """Get a session for interacting with the database."""
        async with AsyncSessionLocal() as session:
            yield session
