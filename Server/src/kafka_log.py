# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""The log of a Kafka reader: the state of its connection rather than each attempt.

librdkafka reports every failed attempt of every connection of a client, on Linux about every
``reconnect.backoff.ms`` while the broker's name does not resolve, and reconnects by itself. A
reader logs one warning when it has lost every broker and one line when the broker answers
again; the attempts in between go to debug. Fatal errors are always logged, any other error once
until its message changes or the broker is reached again.

Only for consumers: with a ``logger`` librdkafka hands its lines over on ``poll``/``consume``,
which a reader calls all the time. A producer that is idle would collect them meanwhile.
"""
import logging
import re
import threading

from confluent_kafka import KafkaError

#: Log facilities of connection attempts and of errors the error callback gets as well.
CONNECTION_FACILITIES = frozenset({"FAIL", "ERROR", "OIDC"})

#: Errors of one connection or request, after which librdkafka connects again by itself.
RECONNECTING = frozenset({
    KafkaError._TRANSPORT, KafkaError._RESOLVE, KafkaError._TIMED_OUT,
    KafkaError.NETWORK_EXCEPTION, KafkaError.BROKER_NOT_AVAILABLE,
})

#: The login failed or the broker's ACLs deny the client.
DENIED = frozenset({
    KafkaError._AUTHENTICATION, KafkaError.SASL_AUTHENTICATION_FAILED,
    KafkaError.TOPIC_AUTHORIZATION_FAILED, KafkaError.GROUP_AUTHORIZATION_FAILED,
    KafkaError.CLUSTER_AUTHORIZATION_FAILED, KafkaError.TRANSACTIONAL_ID_AUTHORIZATION_FAILED,
})

#: Numbers in a message, e.g. a duration or an address, which change from one attempt to the next.
_NUMBERS = re.compile(r"[0-9]+")


class KafkaConnectionLog:
    """``error_cb`` and ``logger`` of the clients of one reader (see :meth:`settings`).

    librdkafka calls both on the thread that polls; :meth:`reachable` runs on the reader's.
    """

    def __init__(self, logger: logging.Logger, client: str):
        self.logger = logger
        self.client = client
        self._lock = threading.Lock()
        self._unreachable = False
        self._last_error = None

    def settings(self) -> dict:
        """The librdkafka settings that route the client's errors and lines here."""
        return {"error_cb": self.on_error, "logger": _LibrdkafkaLog(self.logger, self.client)}

    def on_error(self, error) -> None:
        """The error callback of the reader's clients."""
        if error.fatal():
            self.logger.error(
                "Kafka client %s failed fatally: %s (%s).", self.client, error.str(), error.name())
            return
        code = error.code()
        if code == KafkaError._ALL_BROKERS_DOWN:
            with self._lock:
                first, self._unreachable = not self._unreachable, True
            if first:
                self.logger.warning(
                    "Kafka is unreachable for %s: %s. librdkafka reconnects by itself; "
                    "the next answer from the broker is logged.", self.client, error.str())
            else:
                self._debug(error)
            return
        if code in RECONNECTING:
            self._debug(error)
            return

        key = f"{code}:{_NUMBERS.sub('#', error.str())}"
        with self._lock:
            repeated, self._last_error = key == self._last_error, key
        if repeated:
            self._debug(error)
            return
        level = logging.ERROR if code in DENIED else logging.WARNING
        self.logger.log(level, "Kafka client %s: %s (%s).", self.client, error.str(), error.name())

    def reachable(self) -> None:
        """The broker answered the reader: a message, the end of a partition or an assignment."""
        if not self._unreachable:
            return
        with self._lock:
            if not self._unreachable:
                return
            self._unreachable, self._last_error = False, None
        self.logger.info("%s reaches Kafka again.", self.client)

    def _debug(self, error) -> None:
        self.logger.debug("Kafka client %s: %s (%s).", self.client, error.str(), error.name())


class _LibrdkafkaLog:
    """The ``logger`` librdkafka writes to: ``log(level, "%s [%s] %s", facility, name, message)``.

    Connection attempts go to debug, every other line keeps librdkafka's level.
    """

    def __init__(self, logger: logging.Logger, client: str):
        self._logger = logger
        self._client = client

    def log(self, level: int, msg: str, *args) -> None:
        if args and args[0] in CONNECTION_FACILITIES:
            level = logging.DEBUG
        if self._logger.isEnabledFor(level):
            self._logger.log(level, "librdkafka %s: " + msg, self._client, *args)
