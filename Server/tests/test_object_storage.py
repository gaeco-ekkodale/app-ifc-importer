# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Tests for src/object_storage.py and the object URL parsing of the IDS check."""
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from src.ids_validator import IdsValidator
from src.object_storage import (
    S3Settings,
    create_s3_client,
    ensure_bucket,
    error_code,
    is_not_found,
    read_user_metadata,
)


def client_error(code, status, operation="GetObject"):
    return ClientError(
        {"Error": {"Code": code, "Message": "message"},
         "ResponseMetadata": {"HTTPStatusCode": status}},
        operation,
    )


class TestS3Settings:

    def test_reads_the_s3_variables(self, monkeypatch):
        monkeypatch.setenv("S3_ADDRESS", "http://gaeco-s3:8333/")
        monkeypatch.setenv("S3_ACCESS_KEY", "key")
        monkeypatch.setenv("S3_SECRET_KEY", "secret")

        settings = S3Settings.from_environment()

        assert settings == S3Settings("http://gaeco-s3:8333", "key", "secret")

    def test_falls_back_to_the_local_defaults(self, monkeypatch):
        for name in ("S3_ADDRESS", "S3_ACCESS_KEY", "S3_SECRET_KEY"):
            monkeypatch.delenv(name, raising=False)

        settings = S3Settings.from_environment()

        assert settings == S3Settings("http://localhost:8333", "gaecoadmin", "gaecoadmin")


class TestCreateS3Client:
    """The settings an S3-compatible server (SeaweedFS) needs."""

    @pytest.fixture
    def client(self):
        return create_s3_client(S3Settings("http://gaeco-s3:8333", "key", "secret"))

    def test_talks_to_the_configured_address(self, client):
        assert client.meta.endpoint_url == "http://gaeco-s3:8333"

    def test_signs_for_a_fixed_region_with_path_style_addressing(self, client):
        assert client.meta.region_name == "us-east-1"
        assert client.meta.config.s3["addressing_style"] == "path"
        assert client.meta.config.signature_version == "s3v4"

    def test_sends_and_checks_checksums_only_where_required(self, client):
        assert client.meta.config.request_checksum_calculation == "when_required"
        assert client.meta.config.response_checksum_validation == "when_required"

    def test_presigned_urls_point_at_the_address_with_the_bucket_in_the_path(self, client):
        url = client.generate_presigned_url(
            "get_object", Params={"Bucket": "report-files", "Key": "a/b.html"}, ExpiresIn=60
        )

        assert url.startswith("http://gaeco-s3:8333/report-files/a/b.html?")


class TestEnsureBucket:

    def test_leaves_an_existing_bucket_alone(self):
        s3 = MagicMock()

        ensure_bucket(s3, "ifc-temp")

        s3.head_bucket.assert_called_once_with(Bucket="ifc-temp")
        s3.create_bucket.assert_not_called()

    def test_creates_a_missing_bucket(self):
        s3 = MagicMock()
        s3.head_bucket.side_effect = client_error("404", 404, "HeadBucket")

        ensure_bucket(s3, "ifc-temp")

        s3.create_bucket.assert_called_once_with(Bucket="ifc-temp")

    def test_does_not_hide_any_other_error(self):
        s3 = MagicMock()
        s3.head_bucket.side_effect = client_error("403", 403, "HeadBucket")

        with pytest.raises(ClientError):
            ensure_bucket(s3, "ifc-temp")

        s3.create_bucket.assert_not_called()


class TestNotFound:

    @pytest.mark.parametrize("code,status", [
        ("NoSuchKey", 404), ("NoSuchBucket", 404), ("404", 404), ("NotFound", 404),
    ])
    def test_a_missing_object_or_bucket_is_not_found(self, code, status):
        assert is_not_found(client_error(code, status))

    @pytest.mark.parametrize("error", [
        client_error("AccessDenied", 403), ConnectionError("down"), ValueError("NoSuchKey"),
    ])
    def test_anything_else_is_not(self, error):
        assert not is_not_found(error)

    def test_error_code_of_an_s3_error_and_of_anything_else(self):
        assert error_code(client_error("NoSuchKey", 404)) == "NoSuchKey"
        assert error_code(ValueError("x")) == ""


class TestReadUserMetadata:
    """Metadata keys come back in the server's casing; lookups use lower case."""

    def test_lower_cases_mixed_case_keys(self):
        s3 = MagicMock()
        s3.head_object.return_value = {
            "Metadata": {"Project-Name": "B%C3%BCro", "Building-Node-Id": "n-1", "trade": "HLS"},
        }

        metadata = read_user_metadata(s3, "ifc-temp", "model.ifc")

        s3.head_object.assert_called_once_with(Bucket="ifc-temp", Key="model.ifc")
        assert metadata == {"project-name": "B%C3%BCro", "building-node-id": "n-1", "trade": "HLS"}

    def test_an_object_without_metadata_has_none(self):
        s3 = MagicMock()
        s3.head_object.return_value = {}

        assert read_user_metadata(s3, "ifc-temp", "model.ifc") == {}


class TestIdsValidatorObjectPath:
    """The upload reports the object as <S3_ADDRESS>/<bucket>/<key>; the check reads it back."""

    def test_splits_an_object_url_into_bucket_and_key(self):
        validator = IdsValidator("http://gaeco-s3:8333/ifc-temp/model.ifc", "http://gaeco-s3:8333")

        assert list(validator.parse_ifc_file_path()) == ["ifc-temp", "model.ifc"]

    def test_keeps_slashes_in_the_key(self):
        validator = IdsValidator("https://s3.example.com/ifc-temp/a/b.ifc", "https://s3.example.com/")

        assert list(validator.parse_ifc_file_path()) == ["ifc-temp", "a/b.ifc"]

    def test_takes_a_bucket_relative_path_as_is(self):
        validator = IdsValidator("ifc-temp/model.ifc", "http://gaeco-s3:8333")

        assert list(validator.parse_ifc_file_path()) == ["ifc-temp", "model.ifc"]

    def test_a_bare_name_has_no_bucket(self):
        validator = IdsValidator("model.ifc", "http://gaeco-s3:8333")

        assert validator.parse_ifc_file_path() == ("", "model.ifc")
