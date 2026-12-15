# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""The declarative base every table in this service is mapped onto.

Its own module so that the feature packages do not have to import each other to
share it: ``create_all`` only creates the tables whose modules have been
imported, and having identity depend on project just to reach a base class would
be the wrong reason for that dependency to exist.
"""
from datetime import datetime, timezone

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


def utc_now() -> datetime:
    """The current time in UTC, for the timestamp columns' defaults."""
    return datetime.now(timezone.utc)
