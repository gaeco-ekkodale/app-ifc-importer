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
# UseCase Schema
###############################################################################
"""The use case as the UseCase service describes it.

No longer part of the GraphDataModel: the message names the use case by ID and
every service looks the rest up, so this is only what a direct call to the
UseCase service returns.
"""
from pydantic import BaseModel, Field, ConfigDict


class UseCase(BaseModel):
    """Represents a use case. Originates from UseCase.Data."""
    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(..., alias="Id", description="Primary identifier for the use-case")
    name: str = Field(..., alias="Name", description="The title of the use-case")
    description: str = Field(..., alias="Description", description="The description of the use-case")
