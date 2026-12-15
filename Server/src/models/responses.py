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
# Response Models
###############################################################################
from pydantic import BaseModel
from typing import List, Optional, Dict, Any


class FileUploadResponse(BaseModel):
    """Response model for file upload endpoint."""
    message: str
    filename: str
    file_url: str


class FilePublishResponse(BaseModel):
    """Response model for file publish endpoint."""
    message: str
    file_url: str


class FileMetadata(BaseModel):
    """Model for file metadata in file list."""
    project: str
    filename: str
    created_at: str
    file_url: str


class FileListResponse(BaseModel):
    """Response model for file list endpoint."""
    files: List[FileMetadata]


class ErrorResponse(BaseModel):
    """Response model for error responses."""
    error: str


class ProjectListReponse(BaseModel):
    """Response model for project list endpoint."""
    projects: List[Dict[str, Any]]
