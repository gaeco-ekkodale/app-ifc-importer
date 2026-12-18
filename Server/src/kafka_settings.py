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
# Kafka Settings
###############################################################################
"""How this service logs in to Kafka, and what it reads there.

From the environment come only the broker (``KAFKA_ADDRESS``), the token endpoint
(``KAFKA_TOKEN_ENDPOINT``) and the client (``KEYCLOAK_CLIENT_ID``,
``KEYCLOAK_CLIENT_SECRET``, set by the compose file). The broker accepts only
SASL/OAUTHBEARER with a token of the client's service account (scope ``kafka``);
librdkafka fetches and renews it, and keeps trying while the client does not exist
yet. Every consumer group and transactional id starts with the client id
(``app-ifc-importer.``), which is what the ACLs allow.

The topics read here belong to the services that write them; their names are
part of the contract, fixed here in one place. The topics this service writes
belong to their writers: the inbox to :mod:`src.graph_writer`, the IFC file topic
to :mod:`src.ifc_file_archive`.
"""
import os
from dataclasses import dataclass

# -- consumed topics ----------------------------------------------------------

#: Where the Ontology Service publishes its ontologies, one message per ontology
#: (``Gaeco.Ontology``). The relations of an IFC model are named after their
#: object properties.
ONTOLOGY_TOPIC = "ekkodale.gaeco.core-ontology.public.ontologies"

#: Where the Guideline Service publishes its guidelines, one message per
#: classification (``Gaeco.Guideline``). Elements and their values are classified
#: and keyed by what is found in them.
GUIDELINE_TOPIC = "ekkodale.gaeco.core-guideline.public.guidelines"


@dataclass(frozen=True)
class KafkaSettings:
    """The broker and the client this service logs in as.

    Attributes:
        address: The bootstrap address.
        client_id: the repo name ``app-<name>``; also the principal on the broker.
        client_secret: The client's secret.
        token_endpoint: ``<keycloak>/realms/<realm>/protocol/openid-connect/token``.
    """

    address: str
    client_id: str
    client_secret: str
    token_endpoint: str

    @classmethod
    def from_environment(cls) -> "KafkaSettings":
        """Read the settings; a missing client id, secret or token endpoint fails the start."""
        missing = [
            name for name in ("KEYCLOAK_CLIENT_ID", "KEYCLOAK_CLIENT_SECRET", "KAFKA_TOKEN_ENDPOINT")
            if not os.getenv(name, "").strip()
        ]
        if missing:
            raise RuntimeError(f"{', '.join(missing)} not set: the service cannot log in to Kafka.")

        return cls(
            address=os.getenv("KAFKA_ADDRESS", "localhost:9092").strip(),
            client_id=os.environ["KEYCLOAK_CLIENT_ID"].strip(),
            client_secret=os.environ["KEYCLOAK_CLIENT_SECRET"].strip(),
            token_endpoint=os.environ["KAFKA_TOKEN_ENDPOINT"].strip(),
        )

    def group(self, purpose: str) -> str:
        """A consumer group or transactional id the ACLs allow: ``app-<name>.<purpose>``."""
        return f"{self.client_id}.{purpose}"

    def login(self) -> dict:
        """The librdkafka settings every client of this service starts from."""
        return {
            "bootstrap.servers": self.address,
            "security.protocol": "SASL_PLAINTEXT",
            "sasl.mechanism": "OAUTHBEARER",
            "sasl.oauthbearer.method": "oidc",
            "sasl.oauthbearer.client.id": self.client_id,
            "sasl.oauthbearer.client.secret": self.client_secret,
            "sasl.oauthbearer.token.endpoint.url": self.token_endpoint,
            "sasl.oauthbearer.scope": "kafka",
            # On Linux librdkafka retries a broker whose name does not resolve after this time,
            # without growing it; the default of 100 ms writes a line every 50 to 150 ms.
            "reconnect.backoff.ms": 1000,
        }


def reader_config(kafka: KafkaSettings, purpose: str, show_position: bool = False) -> dict:
    """The settings of a reader that assigns partition 0 itself.

    ``read_committed``, because every topic read here is written in transactions;
    the end of the committed data is reported (``enable.partition.eof``), which is
    where a reader has caught up. No position is taken from the broker. With
    ``show_position`` the positions the reader stores (``store_offsets``) are
    committed, only so that the event router and the broker's tools show how far
    it read; otherwise nothing is committed. A fetch waits up to 5 s for data, so
    an idle reader asks the broker rarely; data still arrives at once.
    """
    group = kafka.group(purpose)
    return {
        **kafka.login(),
        "group.id": group,
        "client.id": group,
        "isolation.level": "read_committed",
        "auto.offset.reset": "error",
        "enable.partition.eof": True,
        "enable.auto.commit": show_position,
        "enable.auto.offset.store": False,
        "fetch.queue.backoff.ms": 0,
        "fetch.wait.max.ms": 5000,
    }
