# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

from typing import List
from pydantic import BaseModel

from src.features.project.schemas import Project

###############################################################################
# Swagger Schema for File Upload Response
###############################################################################
class FileUploadResponse(BaseModel):
    message: str
    filename: str
    file_url: str

class FilePublishResponse(BaseModel):
    message: str
    file_url: str

class ProjectListReponse(BaseModel):
    projects: List[Project]

class ErrorResponse(BaseModel):
    error: str