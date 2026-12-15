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
# Access Rights
###############################################################################
"""Who may see and change the uploads of a use case.

Reads the two topics of the AccessService (``Gaeco.Access``):

- ``ekkodale.gaeco.core-access.public.usergroups``: ``UserGroupUpserted`` under
  ``<userGroupId>``, to map the group paths of a token's ``groups`` claim to ids.
- ``ekkodale.gaeco.core-access.public.classificationrights``: ``ClassificationRightsUpserted``
  under ``<useCaseId>/<userGroupId>/<classification>``. Only the rights on the file
  reference (``mont:IfcFileResource``, :mod:`src.file_reference`) are kept: every
  upload is one, so a right on it is the right on the uploads. Other keys are skipped
  by their key, without reading the body.

A user's right in a use case is the strongest right any of their groups has on any
property of the file reference: ``Read`` lists and downloads the uploads, ``Write``
also uploads, publishes and removes them. Until both topics have caught up a missing
right is not final, so a check answers 503 rather than 403.
"""
import json
import logging
import uuid
from typing import Dict, Iterable, Optional, Set

from fastapi import HTTPException, Request

from src import kafka_settings
from src.file_reference import FILE_RESOURCE_CLASS
from src.replay_consumer import ReplayConsumer, key_parts

USER_GROUP_TOPIC = "ekkodale.gaeco.core-access.public.usergroups"
RIGHTS_TOPIC = "ekkodale.gaeco.core-access.public.classificationrights"

USER_GROUP_UPSERTED = "UserGroupUpserted"
RIGHTS_UPSERTED = "ClassificationRightsUpserted"

READ = "Read"
WRITE = "Write"
_STRENGTH = {READ: 1, WRITE: 2}


def strongest(first: Optional[str], second: Optional[str]) -> Optional[str]:
    """The stronger of two rights; ``None`` is no right."""
    return first if _STRENGTH.get(first, 0) >= _STRENGTH.get(second, 0) else second


class _CatchUp:
    """Whether one of the two topics has been read to its end."""

    def __init__(self):
        self.is_caught_up = False

    def mark_caught_up(self) -> None:
        self.is_caught_up = True


class AccessRights:
    """The user groups and the rights on the file reference read so far."""

    def __init__(self):
        self.user_groups = _CatchUp()
        self.file_rights = _CatchUp()
        self._paths: Dict[str, str] = {}
        self._ids: Dict[str, str] = {}
        self._rights: Dict[str, Dict[str, str]] = {}

    @property
    def is_caught_up(self) -> bool:
        return self.user_groups.is_caught_up and self.file_rights.is_caught_up

    @property
    def group_count(self) -> int:
        return len(self._paths)

    @property
    def rights_count(self) -> int:
        return sum(len(groups) for groups in self._rights.values())

    def put_group(self, group_id: str, path: str) -> None:
        self.remove_group(group_id)
        self._paths[group_id] = path
        self._ids[path] = group_id

    def remove_group(self, group_id: str) -> None:
        path = self._paths.pop(group_id, None)
        if path is not None and self._ids.get(path) == group_id:
            del self._ids[path]

    def put_right(self, use_case_id: str, group_id: str, right: Optional[str]) -> None:
        """The right of a group in a use case; ``None`` removes it."""
        if right is None:
            self.remove_right(use_case_id, group_id)
        else:
            self._rights.setdefault(use_case_id, {})[group_id] = right

    def remove_right(self, use_case_id: str, group_id: str) -> None:
        groups = self._rights.get(use_case_id)
        if groups is not None:
            groups.pop(group_id, None)
            if not groups:
                del self._rights[use_case_id]

    def group_ids(self, group_claims: Iterable[str]) -> Set[str]:
        """The ids of the groups a ``groups`` claim names: full paths, or top-level names."""
        paths = {claim if claim.startswith("/") else "/" + claim for claim in group_claims if claim}
        return {self._ids[path] for path in paths if path in self._ids}

    def right_of(self, use_case_id: str, group_ids: Set[str]) -> Optional[str]:
        """The strongest right of the groups in the use case, or ``None``."""
        right = None
        for group_id, group_right in self._rights.get(use_case_id, {}).items():
            if group_id in group_ids:
                right = strongest(right, group_right)
        return right


class Caller:
    """The rights of the user behind one request.

    Built from the ``groups`` claim of their token. Without ``access`` nothing is
    checked: development, where the token is not checked either.
    """

    def __init__(self, access: Optional[AccessRights], group_claims: Iterable[str] = ()):
        self._access = access
        self._groups = access.group_ids(group_claims) if access is not None else set()

    @classmethod
    def unchecked(cls) -> "Caller":
        return cls(None)

    def has(self, use_case_id: str, right: str) -> bool:
        """Whether the user has *right* in the use case. 503 while the rights are being read."""
        if self._access is None:
            return True
        if not self._access.is_caught_up:
            raise HTTPException(status_code=503, detail="The access rights are still being read.")
        return _STRENGTH.get(self._access.right_of(use_case_id, self._groups), 0) >= _STRENGTH[right]

    def require(self, use_case_id: str, right: str) -> None:
        """Raise 403 unless the user has *right* in the use case."""
        if not self.has(use_case_id, right):
            raise HTTPException(
                status_code=403,
                detail=f"No {right.lower()} right on IFC files in use case {use_case_id}.",
            )


async def calling_user(request: Request) -> Caller:
    """The rights of the user behind the request; a FastAPI dependency."""
    # From app, like the routes take the delivery service: the token check and the
    # rights read from Kafka are built there.
    from app import caller_of

    return await caller_of(request)


def _same_id(body_id, key_id: str) -> bool:
    """Whether an id of the body is missing or names the key's id."""
    if body_id is None:
        return True
    try:
        return str(uuid.UUID(str(body_id))) == key_id
    except ValueError:
        return False


def _read(value: bytes) -> dict:
    event = json.loads(value.decode("utf-8"))
    if not isinstance(event, dict):
        raise ValueError("the body is no object")
    return event


class UserGroupConsumer(ReplayConsumer):
    """Reads the user group topic of the AccessService."""

    KIND = "usergroups"
    TOPIC = USER_GROUP_TOPIC

    def __init__(self, kafka: kafka_settings.KafkaSettings, logger: logging.Logger, access: AccessRights):
        super().__init__(kafka, logger, access.user_groups)
        self.access = access

    def summary(self) -> str:
        return f"{self.access.group_count} user group(s)"

    def apply(self, key: str, ce_type: str, value: Optional[bytes]) -> None:
        try:
            group_id = str(uuid.UUID(key))
        except ValueError:
            if value is None or ce_type != USER_GROUP_UPSERTED:
                return  # a key of a newer contract version
            raise ValueError("the key is no user group id")

        if value is None:
            self.access.remove_group(group_id)
            return
        if ce_type != USER_GROUP_UPSERTED:
            return

        event = _read(value)
        if not _same_id(event.get("UserGroupId"), group_id):
            raise ValueError(f"the body names user group {event.get('UserGroupId')}")
        path = event.get("Path")
        if not isinstance(path, str) or not path:
            raise ValueError("the user group has no path")
        self.access.put_group(group_id, path)


class ClassificationRightsConsumer(ReplayConsumer):
    """Reads the rights topic of the AccessService; keeps the rights on the file reference."""

    KIND = "classificationrights"
    TOPIC = RIGHTS_TOPIC

    def __init__(self, kafka: kafka_settings.KafkaSettings, logger: logging.Logger, access: AccessRights):
        super().__init__(kafka, logger, access.file_rights)
        self.access = access

    def summary(self) -> str:
        return f"{self.access.rights_count} right(s) on {FILE_RESOURCE_CLASS}"

    def apply(self, key: str, ce_type: str, value: Optional[bytes]) -> None:
        parts = key_parts(key)
        if len(parts) == 3 and parts[2] != FILE_RESOURCE_CLASS:
            return
        try:
            if len(parts) != 3:
                raise ValueError(key)
            use_case_id, group_id = str(uuid.UUID(parts[0])), str(uuid.UUID(parts[1]))
        except ValueError:
            if value is None or ce_type != RIGHTS_UPSERTED:
                return  # a key of a newer contract version
            raise ValueError(f"the key is no key of {RIGHTS_UPSERTED}")

        if value is None:
            self.access.remove_right(use_case_id, group_id)
            return
        if ce_type != RIGHTS_UPSERTED:
            return

        event = _read(value)
        if not _same_id(event.get("UseCaseId"), use_case_id) or not _same_id(event.get("UserGroupId"), group_id):
            raise ValueError("the body names another use case or user group")
        if event.get("ClassificationIdentifier") not in (None, FILE_RESOURCE_CLASS):
            raise ValueError(f"the body names classification {event.get('ClassificationIdentifier')}")

        # Entries without a property or with an unknown right count as no right.
        right = None
        for entry in event.get("Properties") or []:
            if isinstance(entry, dict) and entry.get("PropertyIdentifier") and entry.get("Right") in _STRENGTH:
                right = strongest(right, entry["Right"])
        self.access.put_right(use_case_id, group_id, right)
