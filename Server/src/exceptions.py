# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

class IdsException(Exception):
    """Custom exception for IDS errors."""
    
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message

class IfcParserException(Exception):
    """Custom exception for IFC parser errors."""  
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message     
        
class ObjectStorageException(Exception):
    """Custom exception for object storage (S3) errors."""
    
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message 
        