# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

from typing import Optional

from pydantic import BaseModel, ConfigDict

class ProjectBase(BaseModel):
    use_case_id: str
    portfolio_node_id: Optional[str] = None
    project_code: str
    building_name: str
    building_classification: str
    building_node_id: str

class ProjectCreate(ProjectBase):
    pass

class Project(ProjectBase):
    model_config = ConfigDict(from_attributes=True)

    #: The name of the use case, for the client to tell the same building apart.
    use_case_name: Optional[str] = None


class UseCase(BaseModel):
    id: str
    name: str
