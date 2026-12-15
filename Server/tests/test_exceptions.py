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
Tests for custom exception classes in src.exceptions.

Covers:
- Each exception can be raised and caught.
- Exception messages are preserved.
- Inheritance hierarchy (all derive from Exception).
- The `message` attribute is accessible.
"""
import pytest

from src.exceptions import IdsException, IfcParserException, ObjectStorageException


# ===========================================================================
# IdsException
# ===========================================================================

class TestIdsException:

    def test_can_be_raised_and_caught(self):
        with pytest.raises(IdsException):
            raise IdsException("IDS validation failed")

    def test_message_attribute(self):
        exc = IdsException("validation error")
        assert exc.message == "validation error"

    def test_str_representation(self):
        exc = IdsException("some error")
        assert str(exc) == "some error"

    def test_inherits_from_exception(self):
        exc = IdsException("test")
        assert isinstance(exc, Exception)

    def test_caught_by_base_exception(self):
        with pytest.raises(Exception):
            raise IdsException("test")


# ===========================================================================
# IfcParserException
# ===========================================================================

class TestIfcParserException:

    def test_can_be_raised_and_caught(self):
        with pytest.raises(IfcParserException):
            raise IfcParserException("parse error")

    def test_message_attribute(self):
        exc = IfcParserException("bad file")
        assert exc.message == "bad file"

    def test_str_representation(self):
        exc = IfcParserException("error msg")
        assert str(exc) == "error msg"

    def test_inherits_from_exception(self):
        assert issubclass(IfcParserException, Exception)

    def test_not_inherits_from_ids_exception(self):
        """IfcParserException and IdsException are independent."""
        exc = IfcParserException("test")
        assert not isinstance(exc, IdsException)


# ===========================================================================
# ObjectStorageException
# ===========================================================================

class TestObjectStorageException:

    def test_can_be_raised_and_caught(self):
        with pytest.raises(ObjectStorageException):
            raise ObjectStorageException("bucket not found")

    def test_message_attribute(self):
        exc = ObjectStorageException("storage error")
        assert exc.message == "storage error"

    def test_str_representation(self):
        exc = ObjectStorageException("upload failed")
        assert str(exc) == "upload failed"

    def test_inherits_from_exception(self):
        assert issubclass(ObjectStorageException, Exception)

    def test_not_inherits_from_other_custom_exceptions(self):
        exc = ObjectStorageException("test")
        assert not isinstance(exc, IdsException)
        assert not isinstance(exc, IfcParserException)


# ===========================================================================
# Cross-exception tests
# ===========================================================================

class TestExceptionHierarchy:

    @pytest.mark.parametrize(
        "exc_class,msg",
        [
            (IdsException, "ids error"),
            (IfcParserException, "parser error"),
            (ObjectStorageException, "object storage error"),
        ],
    )
    def test_all_custom_exceptions_have_message_attr(self, exc_class, msg):
        exc = exc_class(msg)
        assert hasattr(exc, "message")
        assert exc.message == msg

    @pytest.mark.parametrize(
        "exc_class",
        [IdsException, IfcParserException, ObjectStorageException],
    )
    def test_all_are_subclasses_of_exception(self, exc_class):
        assert issubclass(exc_class, Exception)

    @pytest.mark.parametrize(
        "exc_class",
        [IdsException, IfcParserException, ObjectStorageException],
    )
    def test_all_are_not_subclasses_of_each_other(self, exc_class):
        """Each custom exception is independent — not a subclass of the others."""
        others = {IdsException, IfcParserException, ObjectStorageException} - {exc_class}
        for other in others:
            assert not issubclass(exc_class, other)

    def test_empty_message(self):
        """Empty string is a valid message."""
        for cls in (IdsException, IfcParserException, ObjectStorageException):
            exc = cls("")
            assert exc.message == ""
            assert str(exc) == ""

    def test_long_message(self):
        long_msg = "x" * 10_000
        for cls in (IdsException, IfcParserException, ObjectStorageException):
            exc = cls(long_msg)
            assert exc.message == long_msg
