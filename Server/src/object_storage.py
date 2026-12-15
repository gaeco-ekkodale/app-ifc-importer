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
# Object Storage (S3)
###############################################################################
"""The S3 client every part of this service talks to the object store with.

The platform runs SeaweedFS behind the S3 API (``gaeco-s3`` on the gaeco network).
The client is the AWS SDK, configured the way an S3-compatible server needs it:
path-style addressing, a fixed signing region and no CRC checksums beyond the
ones an operation requires - the SDK sends them by default and S3-compatible
servers reject or mishandle them.
"""
import os
from dataclasses import dataclass

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

#: The S3 error codes of an object that does not exist - its own or its bucket's.
#: ``404``/``NotFound`` is what a HEAD request reports, having no body to name the code in.
NOT_FOUND_CODES = ("NoSuchKey", "NoSuchBucket", "404", "NotFound")


@dataclass(frozen=True)
class S3Settings:
    """Where the object store is and how to sign in to it.

    Attributes:
        address: The endpoint including the scheme, e.g. ``http://gaeco-s3:8333``.
        access_key: The access key.
        secret_key: The secret key.
    """

    address: str
    access_key: str
    secret_key: str

    @classmethod
    def from_environment(cls) -> "S3Settings":
        """Read ``S3_ADDRESS``, ``S3_ACCESS_KEY`` and ``S3_SECRET_KEY``."""
        return cls(
            address=os.getenv("S3_ADDRESS", "http://localhost:8333").rstrip("/"),
            access_key=os.getenv("S3_ACCESS_KEY", "gaecoadmin"),
            secret_key=os.getenv("S3_SECRET_KEY", "gaecoadmin"),
        )


def create_s3_client(settings: S3Settings):
    """An S3 client for *settings*, set up for an S3-compatible server."""
    return boto3.client(
        "s3",
        endpoint_url=settings.address,
        aws_access_key_id=settings.access_key,
        aws_secret_access_key=settings.secret_key,
        region_name="us-east-1",
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            # The SDK sends CRC checksums by default; S3-compatible servers need this off.
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )


def ensure_bucket(s3, bucket: str) -> None:
    """Create *bucket* unless it exists already."""
    try:
        s3.head_bucket(Bucket=bucket)
    except ClientError as error:
        if not is_not_found(error):
            raise
        s3.create_bucket(Bucket=bucket)


def error_code(exception: BaseException) -> str:
    """The S3 error code of *exception*, or an empty string if it is not an S3 error."""
    if not isinstance(exception, ClientError):
        return ""
    return str(exception.response.get("Error", {}).get("Code", ""))


def is_not_found(exception: BaseException) -> bool:
    """Whether *exception* says only that the object or its bucket does not exist."""
    if not isinstance(exception, ClientError):
        return False
    status = exception.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return error_code(exception) in NOT_FOUND_CODES or status == 404


def read_user_metadata(s3, bucket: str, key: str) -> dict:
    """The user metadata of an object, with lower-case keys.

    The SDK hands the keys back in whatever case the server sends them; SeaweedFS
    does not lower-case them the way AWS does.
    """
    metadata = s3.head_object(Bucket=bucket, Key=key).get("Metadata", {})
    return {name.lower(): value for name, value in metadata.items()}
