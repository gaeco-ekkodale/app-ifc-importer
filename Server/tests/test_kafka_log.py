# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

import logging

from confluent_kafka import KafkaError

from src.kafka_log import KafkaConnectionLog

LOGGER = "test.kafka_log"


def error(code, reason="", fatal=False):
    return KafkaError(code, reason, fatal=fatal)


def records(caplog, level=logging.INFO):
    return [(r.levelno, r.getMessage()) for r in caplog.records if r.levelno >= level]


def test_a_lost_broker_is_one_warning_and_its_answer_one_line(caplog):
    caplog.set_level(logging.DEBUG, LOGGER)
    log = KafkaConnectionLog(logging.getLogger(LOGGER), "app-ifc-importer.state")

    for _ in range(3):
        log.on_error(error(KafkaError._RESOLVE, "Failed to resolve 'broker:29092'"))
        log.on_error(error(KafkaError._ALL_BROKERS_DOWN, "1/1 brokers are down"))
    log.reachable()
    log.reachable()

    assert records(caplog) == [
        (logging.WARNING, (
            "Kafka is unreachable for app-ifc-importer.state: 1/1 brokers are down. "
            "librdkafka reconnects by itself; the next answer from the broker is logged.")),
        (logging.INFO, "app-ifc-importer.state reaches Kafka again."),
    ]


def test_another_error_is_logged_once_until_its_message_changes(caplog):
    log = KafkaConnectionLog(logging.getLogger(LOGGER), "c")

    log.on_error(error(KafkaError.TOPIC_AUTHORIZATION_FAILED, "denied after 12 ms"))
    log.on_error(error(KafkaError.TOPIC_AUTHORIZATION_FAILED, "denied after 40 ms"))
    log.on_error(error(KafkaError._MSG_TIMED_OUT, "timed out"))
    log.on_error(error(KafkaError._MSG_TIMED_OUT, "timed out", fatal=True))

    levels = [level for level, _ in records(caplog, logging.WARNING)]
    assert levels == [logging.ERROR, logging.WARNING, logging.ERROR]


def test_librdkafka_connection_lines_go_to_debug(caplog):
    caplog.set_level(logging.DEBUG, LOGGER)
    librdkafka = KafkaConnectionLog(logging.getLogger(LOGGER), "c").settings()["logger"]

    librdkafka.log(logging.ERROR, "%s [%s] %s", "FAIL", "rdkafka#consumer-1", "Failed to resolve")
    librdkafka.log(logging.WARNING, "%s [%s] %s", "CONFWARN", "rdkafka#consumer-1", "unused")

    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.DEBUG, "librdkafka c: FAIL [rdkafka#consumer-1] Failed to resolve"),
        (logging.WARNING, "librdkafka c: CONFWARN [rdkafka#consumer-1] unused"),
    ]
