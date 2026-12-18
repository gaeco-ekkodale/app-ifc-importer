# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

import asyncio
from collections import Counter
from contextlib import asynccontextmanager
import logging
from typing import List
from fastapi import Depends, FastAPI, File, UploadFile, WebSocket, WebSocketDisconnect, Query, HTTPException, Request, WebSocketException, status
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
import os
import tempfile
from datetime import timedelta
import datetime
import jwt
import ifcopenshell
from ifctester import reporter, ids
from botocore.exceptions import ClientError
from jwt import PyJWKClient
from jwt.exceptions import InvalidTokenError, PyJWKClientError
from src.features.project.crud import AmbiguousBuildingCode, get_project_by_code, get_project_by_node
from src.features.identity.crud import (
    ImportSourceNameTaken,
    delivered_by,
    find_or_create_import_source,
    get_import_source,
    get_import_sources,
    rename_import_source,
)
from src.access_rights import (
    AccessRights, Caller, ClassificationRightsConsumer, UserGroupConsumer, WRITE, calling_user,
)
from src.assigned_use_cases import AssignedUseCases, assigned_use_cases
from src.state_reader import GraphStateReader, StateStore
from src.guideline_catalog import Guidelines
from src.guideline_consumer import GuidelineConsumer
from src.ontology_consumer import OntologyConsumer
from src.ontology_relations import OntologyRelations
from src.usecase_consumer import UseCaseConsumer, UseCases
from src.graph_writer import GraphWriter
from src.kafka_settings import KafkaSettings
from confluent_kafka import Producer
from src.import_delivery import GraphDeliveryMayHaveOccurred, ImportDeliveryService
from src.ifc_file_archive import IfcFileArchive, IfcFileArchiveError, archive_bucket_name, ensure_topic
from confluent_kafka.admin import AdminClient
from src.file_reference import FileReference, file_reference_key
from src.database import Database, AsyncSessionLocal
from src.building_attachment import BuildingAttachment
from src.html_modifier import modify_html
from src.exceptions import IdsException
from src.ids_validator import IdsValidator
from src.connection_manager import ConnectionManager
from src.models import FileUploadResponse, FilePublishResponse, ErrorResponse
from src.routes import imports, project
from src.ifc_graph_parser import IfcGraphParser
from src.object_storage import S3Settings, create_s3_client, ensure_bucket, read_user_metadata
import uuid
import io
import zipfile
import re
import base64
import string
from urllib.parse import quote, unquote

###############################################################################
# Load Environment Variables
###############################################################################

# General
# "development" (any case) switches off the token and rights check. Opt-in only: without
# ENVIRONMENT the service runs as production.
ENVIRONMENT = os.getenv("ENVIRONMENT", "production")

# S3 Object Storage (SeaweedFS)
S3 = S3Settings.from_environment()
IDS_BUCKET_NAME = os.getenv("IDS_BUCKET_NAME", "ids-files")
REPORT_BUCKET_NAME = os.getenv("REPORT_BUCKET_NAME", "report-files")
IFC_TEMP_BUCKET_NAME = os.getenv("IFC_TEMP_BUCKET_NAME", "ifc-temp")
# Published models, kept for the consumers that need their geometry (see
# src/ifc_file_archive.py).
IFC_BUCKET_NAME = archive_bucket_name(os.getenv("IFC_BUCKET_NAME"))

# Kafka: the broker, the token endpoint and the client app-ifc-importer. No import use case is
# configured here: which one an upload belongs to follows from the building it is
# published against.
KAFKA = KafkaSettings.from_environment()

# Keycloak
# SERVER_URL is how this service reaches Keycloak; AUTHORITY is the issuer in the tokens that
# arrive. Behind a container network those differ (keycloak-server:8080 vs. the browser's host),
# so the issuer must not be derived from the address the keys are fetched from.
KEYCLOAK_SERVER_URL = os.getenv("KEYCLOAK_SERVER_URL", "http://localhost:9345")
KEYCLOAK_REALM = os.getenv("KEYCLOAK_REALM", "gaeco")
KEYCLOAK_JWKS_URL = f"{KEYCLOAK_SERVER_URL.rstrip('/')}/realms/{KEYCLOAK_REALM}/protocol/openid-connect/certs"
KEYCLOAK_AUTHORITY = os.getenv(
    "KEYCLOAK_AUTHORITY", f"{KEYCLOAK_SERVER_URL.rstrip('/')}/realms/{KEYCLOAK_REALM}"
)

# Configure logging
logging.basicConfig(level=logging.INFO)
logging.getLogger('sqlalchemy.engine').setLevel(logging.WARNING) 
logger = logging.getLogger(__name__)

# Log all environment variables
logger.info(f"S3_ADDRESS: {S3.address}")
logger.info(f"S3_ACCESS_KEY: {S3.access_key}")
logger.info(f"S3_SECRET_KEY: {'*' * len(S3.secret_key)}")
logger.info(f"KAFKA_ADDRESS: {KAFKA.address} as {KAFKA.client_id}")
logger.info(f"KEYCLOAK_SERVER_URL: {KEYCLOAK_SERVER_URL}")
logger.info(f"KEYCLOAK_REALM: {KEYCLOAK_REALM}")
logger.info(f"KEYCLOAK_AUTHORITY: {KEYCLOAK_AUTHORITY}")

###############################################################################
# Development Environment Check
###############################################################################
def is_development():
    return ENVIRONMENT.strip().lower() == "development"

###############################################################################
# Keycloak Authentication
###############################################################################
jwks_client = PyJWKClient(KEYCLOAK_JWKS_URL)

async def require_keycloak_token(
    request: Request = None,
    websocket: WebSocket = None,
):
    """Validate the access token against the realm's keys; it must name app-ifc-importer in ``aud``."""
    connection = request or websocket
    if connection is None:
        raise HTTPException(status_code=401, detail="No request context available")

    token = None
    auth_header = connection.headers.get("Authorization")
    if auth_header:
        scheme, _, token = auth_header.partition(" ")
        if scheme.lower() != "bearer" or not token:
            if websocket is not None:
                raise WebSocketException(code=status.WS_1008_POLICY_VIOLATION, reason="Invalid Authorization header")
            raise HTTPException(status_code=401, detail="Invalid Authorization header")
    elif websocket is not None:
        # Token is sent via the Sec-WebSocket-Protocol header by the client.
        # This avoids exposing the token in query parameters (visible in logs/proxies).
        protocols = websocket.headers.get("sec-websocket-protocol", "")
        token = protocols.strip() if protocols else None
        if not token:
            raise WebSocketException(code=status.WS_1008_POLICY_VIOLATION, reason="Missing authentication token")
    else:
        raise HTTPException(status_code=401, detail="Missing Authorization header")

    try:
        signing_key = jwks_client.get_signing_key_from_jwt(token).key
        decode_options = {
            "verify_signature": True,
            "verify_exp": True,
            "verify_iat": True,
            "verify_nbf": True,
            "verify_iss": not is_development(),
            # The PluginHost exchanges the user's token for one of this app's client:
            # it names app-ifc-importer in aud. A token of another client is refused.
            "verify_aud": True,
        }

        decode_args = {
            "jwt": token,
            "key": signing_key,
            "algorithms": ["RS256"],
            "issuer": KEYCLOAK_AUTHORITY,
            "audience": KAFKA.client_id,
            "options": decode_options,
        }

        payload = jwt.decode(**decode_args)
        return payload
    except HTTPException:
        raise
    except PyJWKClientError as exc:
        logger.error("Could not fetch or use Keycloak JWKS: %s", exc)
        if websocket is not None:
            raise WebSocketException(code=status.WS_1011_INTERNAL_ERROR, reason="Authentication service unavailable")
        raise HTTPException(status_code=503, detail="Authentication service unavailable")
    except InvalidTokenError as exc:
        logger.warning("Invalid JWT token: %s", exc)
        if websocket is not None:
            raise WebSocketException(code=status.WS_1008_POLICY_VIOLATION, reason="Invalid authentication token")
        raise HTTPException(status_code=401, detail="Invalid authentication token")
    except Exception as exc:
        logger.error("Unexpected authentication error: %s", exc)
        if websocket is not None:
            raise WebSocketException(code=status.WS_1011_INTERNAL_ERROR, reason="Authentication service unavailable")
        raise HTTPException(status_code=503, detail="Authentication service unavailable")

async def caller_of(request: Request) -> Caller:
    """The rights of the user behind the request; unchecked in development, like the token."""
    if is_development():
        return Caller.unchecked()
    payload = await require_keycloak_token(request=request)
    return Caller(access_rights, payload.get("groups") or [])

AUTH_401_RESPONSE = {
    "description": "Unauthorized - missing or invalid bearer token",
    "content": {
        "application/json": {
            "schema": {
                "type": "object",
                "properties": {
                    "detail": {"type": "string"}
                },
                "required": ["detail"]
            },
            "example": {"detail": "Invalid authentication token"}
        }
    }
}

###############################################################################
# Kafka Setup
###############################################################################
delivery = ImportDeliveryService(GraphWriter(KAFKA, logger), logger)
attachment_rule = BuildingAttachment(logger=logger)
ontology = OntologyRelations(logger)
guidelines = Guidelines()
use_cases = UseCases()
access_rights = AccessRights()
assignments = AssignedUseCases(KAFKA)
state_reader = GraphStateReader(KAFKA, logger, StateStore(AsyncSessionLocal), use_cases)

###############################################################################
# Database Startup and Shutdown
###############################################################################
@asynccontextmanager
async def lifespan(app: FastAPI):
    db = Database()
    await db.connect()
    await db.create_tables()
    
    tasks = [
        asyncio.create_task(consumer.consume())
        for consumer in (
            state_reader,
            OntologyConsumer(KAFKA, logger, ontology),
            GuidelineConsumer(KAFKA, logger, guidelines),
            UseCaseConsumer(KAFKA, logger, use_cases),
            UserGroupConsumer(KAFKA, logger, access_rights),
            ClassificationRightsConsumer(KAFKA, logger, access_rights),
        )
    ] + [asyncio.create_task(keep_file_topic())]

    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        try:
            await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            await db.close()
            logger.info("Kafka readers stopped.")
    
###############################################################################
# FastAPI Initialization
###############################################################################

# Main app (all REST endpoints protected by Keycloak)
app = FastAPI(
    lifespan=lifespan,
    docs_url="/swagger",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    dependencies= [] if is_development() else [Depends(require_keycloak_token)],
    responses={401: AUTH_401_RESPONSE},
    title="IFC Parser API",
    description="IFC file parsing and GraphDataModel generation",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(project.router, responses={401: AUTH_401_RESPONSE})
app.include_router(imports.router, responses={401: AUTH_401_RESPONSE})

manager = ConnectionManager()

###############################################################################
# Websocket Endpoint
###############################################################################
@app.websocket("/ws/{client_id}")
async def websocket_endpoint(websocket: WebSocket, client_id: str):
    # Validate JWT token from Sec-WebSocket-Protocol header
    await require_keycloak_token(websocket=websocket)
    
    # The token was sent as a WebSocket subprotocol; echo it back in accept()
    # so the browser completes the handshake successfully.
    token = websocket.headers.get("sec-websocket-protocol", "").strip()
    await manager.connect(client_id, websocket, subprotocol=token)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(client_id)

###############################################################################
# S3 Client Initialization
###############################################################################
s3_client = create_s3_client(S3)

# Ensure buckets exist. The IDS bucket belongs in here too: its contents are supplied by
# an operator, but without the bucket every upload fails on the validation step.
#
# The IFC bucket is back for the published models only: the graph has no geometry, and
# consumers that draw the building (RoomBooking) read it from the latest published version
# of every upload (src/ifc_file_archive.py). Everything else still only passes through the
# temp bucket.
for bucket in [IFC_TEMP_BUCKET_NAME, IFC_BUCKET_NAME, REPORT_BUCKET_NAME, IDS_BUCKET_NAME]:
    ensure_bucket(s3_client, bucket)

# Announces published models on the app's public topic. A producer of its own: the
# graph writer is transactional and writes only into the inbox.
ifc_archive = IfcFileArchive(
    s3_client,
    IFC_BUCKET_NAME,
    lambda: Producer({
        **KAFKA.login(),
        "enable.idempotence": True,
        "compression.type": "zstd",
        "message.timeout.ms": IfcFileArchive.MESSAGE_TIMEOUT_MS,
    }),
    logger,
    source=KAFKA.client_id,
)


async def keep_file_topic():
    """Create or correct the IFC file topic; publish every upload again into a new one.

    The writer owns its topic: a topic that is created here holds nothing (it was
    never there, or Kafka lost it), so the latest stored version of every upload is
    announced again. Retried with a growing pause while the broker is not reachable.
    """
    delay = 1.0
    while True:
        try:
            created = await asyncio.to_thread(ensure_topic, AdminClient(KAFKA.login()), logger)
            break
        except Exception as error:  # noqa: BLE001 - the broker may not be up yet
            logger.warning("Could not set up %s, trying again in %ss: %s", IfcFileArchive.TOPIC, delay, error)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60.0)

    if not created:
        return

    # Read first: the announcements below may wait a long time and hold no connection.
    announcements = []
    async with AsyncSessionLocal() as session:
        for source in await get_import_sources(session):
            stored = await ifc_archive.latest(
                import_source_id=source.id,
                use_case_id=source.use_case_id,
                building_node_id=source.building_node_id,
            )
            if stored is None:
                continue
            reference = file_reference_key(source.id)
            file_node_id = next((
                node.node_id for node in await delivered_by(session, source.id)
                if (node.classification_identifier, node.source_id) == tuple(reference)
            ), None)
            try:
                project = await get_project_by_node(session, source.building_node_id, source.use_case_id)
            except AmbiguousBuildingCode:
                project = None
            announcements.append(dict(
                import_source_id=source.id,
                use_case_id=source.use_case_id,
                building_node_id=source.building_node_id,
                project_code=project.project_code if project else "",
                trade=source.trade or "",
                file_name=source.file_name,
                file_node_id=file_node_id,
            ))

    # Nothing else announces these again, so each is announced until the broker confirms.
    announced = 0
    for fields in announcements:
        if await ifc_archive.announce_latest(**fields):
            announced += 1
    logger.info("Announced the files of %d upload(s) on the new %s.", announced, IfcFileArchive.TOPIC)

# A temp object is dropped once its publish went through, and kept when the publish
# failed so it can be retried without uploading again. What is never published - an
# upload that was abandoned, a publish that kept failing - expires here instead of
# piling up.
IFC_TEMP_RETENTION_DAYS = 7
try:
    s3_client.put_bucket_lifecycle_configuration(
        Bucket=IFC_TEMP_BUCKET_NAME,
        LifecycleConfiguration={"Rules": [{
            "ID": "expire-unpublished-uploads",
            "Filter": {"Prefix": ""},
            "Status": "Enabled",
            "Expiration": {"Days": IFC_TEMP_RETENTION_DAYS},
        }]},
    )
except ClientError as lifecycle_error:
    logger.warning(
        "Could not set the expiry on %s; unpublished uploads will stay: %s",
        IFC_TEMP_BUCKET_NAME, lifecycle_error,
    )
        
###############################################################################
# Object Metadata Encoding
###############################################################################
# S3 signs user metadata as HTTP headers. A header value outside ASCII makes the
# signature the client computes differ from the one the server computes, and the upload
# then fails with SignatureDoesNotMatch - which names neither the header nor the
# character that caused it. A single umlaut in a file name is enough.
#
# Percent-encoding keeps plain ASCII values readable in the storage console and escapes
# the rest. "%" has to be escaped too, or a value that already contains one would not
# survive the round trip.
_METADATA_SAFE = r""" !"#$&'()*+,-./:;<=>?@[\]^_`{|}~"""

# Object tags are far stricter: letters, digits, spaces and + - = . _ : / @ only.
# Percent-encoding is rejected there as well (InvalidTag), so a tag carries a readable
# approximation and the metadata above stays the authoritative copy.
_TAG_ALLOWED = frozenset(string.ascii_letters + string.digits + " +-=._:/@")


def encode_metadata_value(value: str) -> str:
    """Make *value* safe to send as an S3 user-metadata header."""
    return quote(str(value), safe=_METADATA_SAFE)


def decode_metadata_value(value):
    """Read back a value written by :func:`encode_metadata_value`."""
    return unquote(value) if value else value


def sanitize_tag_value(value: str) -> str:
    """Reduce *value* to the character set S3 object tags accept."""
    return "".join(character if character in _TAG_ALLOWED else "_" for character in str(value))


# The user-metadata keys of an upload: without the x-amz-meta- prefix (the SDK adds it),
# in lower case (read_user_metadata lower-cases what the server returns).
META_FILENAME = "filename"
META_PROJECT_NAME = "project-name"
META_CREATED_AT = "created-at"
META_BUILDING_NODE_ID = "building-node-id"
META_USE_CASE_ID = "use-case-id"
META_TRADE = "trade"


###############################################################################
# Object Storage Helpers
###############################################################################
def object_url(bucket: str, key: str) -> str:
    """The address of an object, as the upload reports it and the IDS check reads it back."""
    return f"{S3.address}/{bucket}/{key}"


def list_object_names(bucket: str) -> List[str]:
    """The keys of every object in *bucket*, page by page."""
    paginator = s3_client.get_paginator("list_objects_v2")
    return [
        entry["Key"]
        for page in paginator.paginate(Bucket=bucket)
        for entry in page.get("Contents", [])
    ]


def read_object(bucket: str, key: str) -> bytes:
    """The content of a small object - an IDS file - in memory."""
    body = s3_client.get_object(Bucket=bucket, Key=key)["Body"]
    try:
        return body.read()
    finally:
        body.close()


###############################################################################
# IDS Validator
###############################################################################
async def perform_ids_check(file_url: str, client_id: str, trades: List[str] = []):
    """
    Given an IFC file URL in the object store, run an IDS check. Return a dict summarizing success/failure.

    Args:
        file_url (str): URL of the IFC file in the object store
        client_id (str): ClientID of the WebSocket client
        trades (List[str], optional): List of Trades (Architektur,...) used for filtering the IDS files. Defaults to [].

    Returns:
        _type_: {
            status (str): "OK" or "ERROR",
            message (str): Error message if status is "ERROR",
            file_url (str): URL of the IFC file in the object store,
            report_url (str): List of the URLS of the report files in the object store,
            custom_report (List): List of custom reports for each IDS file
        }
    """
    # default values for filtering IDS files (replace by context given by UI)
    domains = []
    phases = []
    
    ids_validator = IdsValidator(file_url=file_url, storage_address=S3.address)
    bucket_name, ifc_filename = ids_validator.parse_ifc_file_path()
    logger.info(f"Parsed bucket name: {bucket_name}, IFC filename: {ifc_filename}")
    
    if len(bucket_name) == 0:
        return {
            "status": "ERROR",
            "message": f"Could not parse the object storage path from {file_url}"
        }

    # Download from the object store to temp
    temp_ifc_path = tempfile.NamedTemporaryFile(delete=False).name
    try:
        s3_client.download_file(bucket_name, ifc_filename, temp_ifc_path)
    except ClientError as e:
        return {
            "status": "ERROR",
            "message": f"S3 error: {str(e)}"
        }

    await manager.send_message(client_id, 1, f"Prüfe ({ifc_filename})", "loading")
    
    # get IDS files from the object store and store them in a dict with (filename, content) pairs
    ids_files = {}
    for object_name in list_object_names(IDS_BUCKET_NAME):
        if ids_validator.is_not_filtered(object_name, domains, trades, phases):
            ids_files[object_name] = read_object(IDS_BUCKET_NAME, object_name)
    
    if (len(ids_files) == 0):
        # Nothing to validate against. Reported as a finished step rather than left
        # silent: the caller returns here, so without a message the client would keep
        # showing a spinner on this step for the rest of the session. It is not an
        # error either - no specification has been published for this trade yet, and
        # that must not block the upload from being released.
        message = "Keine IDS-Prüfung hinterlegt - Modell wurde nicht geprüft"
        logger.warning(
            "No IDS files matched the filters (trades=%s) - skipping validation for %s.",
            trades, ifc_filename,
        )
        await manager.send_message(client_id, 1, message, "success")
        return {
            "status": "SKIPPED",
            "message": message
        }
    
    try:
        ifc_model = ifcopenshell.open(temp_ifc_path)
    except Exception as ex:
        return {
            "status": "ERROR",
            "message": f"Failed to open IFC: {str(ex)}"
        }

    try: 
        results = ids_validator.check_ids_files(ids_files=ids_files, ifc_model=ifc_model)
        logger.info("Validation successful")
    except IdsException as error:
        logger.error(f"IDS validation error: {error}")
        return {
            "status": "ERROR",
            "message": error.message
        }

    await manager.send_message(client_id, 1, "Generiere IDS Validierungsberichte", "loading")
    
    # Generate a JSON report
    ifc_filename_without_ext = os.path.splitext(ifc_filename)[0]
    
    # Write report of IDS specification to the object store
    report_urls = []
    message_step = 0
    for result in results:
        # only write report file if validation failed
        ids_file = result["ids_file"]
        is_valid_ifc = len(result["report"]) == 0
        logger.info(f"Validation result for {ids_file}: {'valid' if is_valid_ifc else 'invalid'}")
        
        html_url, html_report_url = store_report(ifc_filename_without_ext, ids_file, result["ids_spec"], format=".html")
        report_urls.append(html_report_url)
        
        # generate reports and store them in the object store
        if (not is_valid_ifc):
            bcf_url, bcf_report_url = store_report(ifc_filename_without_ext, ids_file, result["ids_spec"], format=".bcf")
            report_urls.append(bcf_report_url)
        
        # send message to client
        message_step += 1
        await manager.send_message(
            client_id=client_id,
            step=message_step, 
            message=is_valid_ifc and f"Validierung gegen {ids_file} war erfolgreich [Report in neuem Tab öffnen]({html_url})" 
                or f"Validierung gegen {ids_file} fehlgeschlagen [Report in neuem Tab öffnen]({html_url}) [Report als BCF herunterladen]({bcf_url})",
            status=is_valid_ifc and "success" or "error")
    os.remove(temp_ifc_path)
    
    return {
        "status": "OK",
        "file_url": file_url, 
        "report_url": report_urls,
        "custom_report": [result["report"] for result in results]
    }
  
def store_report(ifc_filename: str, ids_file: str, ids_spec: ids.Ids, format=".html"):
    """
    Generates and stores a report of the IDS specification in the object store.
    
    Args:
        ifc_filename (str): name of the IFC file that was used for validation
        ids_file (str): name of the IDS file that was used for validation
        ids_spec (ifctester.ids.IDS): IDS specification result
        format (str, optional): supported file extension. Defaults to ".html".

    Raises:
        NotImplementedError: raised if the format is not supported

    Returns:
        _type_: (str, str) - URLs to the report file (content and object storage link)
    """
    file_name = f"{ifc_filename}/{ids_file}" + format   
    temp_path = tempfile.NamedTemporaryFile(delete=False).name 
    if format == ".html":
        reporter_instance = reporter.Html(ids_spec)
        content_type = "text/html"
        response_header = content_type
    elif format == ".json":
        reporter_instance = reporter.Json(ids_spec)
        content_type = "application/json"
        response_header = f"attachment; filename={file_name}"
    elif format == ".bcf":
        reporter_instance = reporter.Bcf(ids_spec)
        content_type = "application/json"
        response_header = f"attachment; filename={file_name}"
    else:
        raise NotImplementedError("Unsupported format")
    
    logger.info(f"Storing report in {file_name}")
    reporter_instance.report()
    reporter_instance.to_file(temp_path)
    
    # translate and modify HTML
    if format == ".html":
        modify_html(temp_path)
        
    # store report
    s3_client.upload_file(
        temp_path,
        REPORT_BUCKET_NAME,
        file_name,
        ExtraArgs={"ContentType": content_type},
    )

    logger.info(f"Report stored in the object store: {file_name}")

    url = s3_client.generate_presigned_url(
        "get_object",
        Params={
            "Bucket": REPORT_BUCKET_NAME,
            "Key": file_name,
            "ResponseContentDisposition": response_header,
        },
        ExpiresIn=int(timedelta(days=7).total_seconds()),
    )
    report_url = object_url(REPORT_BUCKET_NAME, file_name)
    os.remove(temp_path)
    return url, report_url

###############################################################################
# File Upload Endpoint
###############################################################################
@app.post("/upload/", response_model=FileUploadResponse, responses={
    500: {"model": ErrorResponse}
})
async def upload_file(
    file: UploadFile = File(...),
    project_code: str = Query(...),
    client_id: str = Query(...),
    trades: List[str] = Query(default=[]),
    use_case_id: str = Query(
        ...,
        min_length=1,
        description="The use case the building was selected in. The upload is written "
                    "through it, and its rights decide.",
    ),
    building_node_id: str = Query(
        ...,
        min_length=1,
        description="The node GUID of the building this model belongs to. What the "
                    "publish resolves against; the code is only a label, and two "
                    "buildings may carry the same one.",
    ),
    trade: str = Query(
        default="",
        description="The discipline the model is uploaded under - the tab the user "
                    "was on. Separate from `trades`, which selects the IDS to check "
                    "against: this one identifies the model and decides where it is "
                    "listed afterwards.",
    ),
    caller: Caller = Depends(calling_user),
    assigned: AssignedUseCases = Depends(assigned_use_cases),
):
    """
    Upload an IFC file, store it in the object store, and notify Kafka and WebSocket clients.

    Needs the write right on IFC files in the use case, and the app assigned to it.
    """
    caller.require(use_case_id, WRITE)
    await assigned.require(use_case_id)
    try:
        # Validate that the uploaded file is an IFC file
        if not file.filename.lower().endswith('.ifc'):
            raise ValueError(f"File name not ending with .ifc for file: {file.filename}")

        await manager.send_message(client_id, 0, "Datei wird hochgeladen", "loading")

        # basename: a client-chosen name must not leave ./temp (path traversal).
        file_location = os.path.join("./temp", os.path.basename(file.filename))
        os.makedirs("./temp", exist_ok=True)

        with open(file_location, "wb") as temp_file:
            content = await file.read()
            temp_file.write(content)

        # Upload to the object store
        new_filename = file.filename
        created_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        metadata = {
            META_FILENAME: encode_metadata_value(file.filename),  # Originaldateiname
            META_PROJECT_NAME: encode_metadata_value(project_code),  # Projektname
            META_CREATED_AT: created_at,  # Erstellungsdatum
        }

        # The building the publish will attach the model to. Carried beside the
        # code because the code does not identify a building: two of them may
        # legitimately carry the same one, and resolving by it would attach the
        # model to whichever row happened to come back first.
        metadata[META_BUILDING_NODE_ID] = encode_metadata_value(building_node_id)
        metadata[META_USE_CASE_ID] = encode_metadata_value(use_case_id)

        # The discipline travels with the object so the publish can file the model
        # under it, and so the stored-file list can be narrowed to one tab.
        if trade:
            metadata[META_TRADE] = encode_metadata_value(trade)

        # Erstelle Tags
        tags = {
            "filename": sanitize_tag_value(file.filename),
            "project_name": sanitize_tag_value(project_code),
            "created_at": created_at,
        }
        if trade:
            tags["trade"] = sanitize_tag_value(trade)
        # From the file on disk, in parts above the SDK's multipart threshold, so the
        # upload to the object store never holds the model in memory.
        s3_client.upload_file(
            file_location,
            IFC_TEMP_BUCKET_NAME,
            new_filename,
            ExtraArgs={
                "ContentType": file.content_type or "application/octet-stream",
                "Metadata": metadata,
            },
        )
        s3_client.put_object_tagging(
            Bucket=IFC_TEMP_BUCKET_NAME,
            Key=new_filename,
            Tagging={"TagSet": [{"Key": key, "Value": value} for key, value in tags.items()]},
        )

        os.remove(file_location)

        file_url = object_url(IFC_TEMP_BUCKET_NAME, new_filename)
        await manager.send_message(client_id, 0, "Hochladen abgeschlossen", "success")
        logger.info(f"File uploaded to the object store: {file_url} for project {project_code}")

        # TODO: process validation results
        validation_result = await perform_ids_check(file_url, client_id, trades)
        return JSONResponse(FileUploadResponse(
            message="IFC file uploaded successfully",
            filename=new_filename,
            file_url=file_url
        ).dict())

    except ClientError as e:
        return JSONResponse({"error": f"S3 error: {str(e)}"}, status_code=500)
    except Exception as e:
        return JSONResponse({"error": f"An unexpected error occurred: {str(e)}"}, status_code=500)
    

###############################################################################
# File Publish Endpoint
###############################################################################
class PublishRefused(Exception):
    """A publish that cannot go ahead as asked, through no fault of the service.

    Kept apart from the failures below it so the client is told what to change
    rather than that something broke.
    """

    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.status_code = status_code


async def _resolve_building(session, metadata, project_code: str, assigned: AssignedUseCases):
    """The building this upload belongs to.

    By node GUID when the upload carried one, which is the only reliable answer:
    a building code is a property value, and two buildings may carry the same one.
    Falls back to the code for objects uploaded before the GUID was recorded, and
    says so. That fallback refuses a code more than one building carries rather
    than picking one of them. Without a use case, only assigned use cases are
    searched: the kept rows of the others are hidden.
    """
    building_node_id = decode_metadata_value(metadata.get(META_BUILDING_NODE_ID))
    use_case_id = decode_metadata_value(metadata.get(META_USE_CASE_ID))

    if building_node_id and use_case_id:
        return await get_project_by_node(session, building_node_id, use_case_id)

    try:
        assigned_ids = await assigned.ids()
    except HTTPException as unknown:
        raise PublishRefused(unknown.detail, unknown.status_code) from unknown

    if building_node_id:
        try:
            return await get_project_by_node(session, building_node_id, use_case_ids=assigned_ids)
        except AmbiguousBuildingCode as ambiguous:
            raise PublishRefused(f"{ambiguous} Upload the file again.") from ambiguous

    logger.warning(
        "Upload for '%s' carries no building node id; falling back to the building code, "
        "which does not identify a building uniquely.", project_code,
    )

    try:
        return await get_project_by_code(session, project_code, assigned_ids)
    except AmbiguousBuildingCode as ambiguous:
        raise PublishRefused(f"{ambiguous} Upload the file again.") from ambiguous


async def _resolve_replacement(
    session, import_source_id: str, db_project, filename: str, trade: str
):
    """The upload being replaced, with its file name brought up to date.

    Refuses an upload that belongs to another building rather than moving it. The
    model would keep its nodes but change which building it hangs off, and the
    building it left would silently lose its model - a rename of the relationship
    dressed up as a file upload.

    Refuses one of another discipline for the same reason: the file was checked
    against the IDS of the discipline it was uploaded under, and replacing a model
    of another one would file it there unchecked.
    """
    import_source = await get_import_source(session, import_source_id)

    if import_source is None:
        raise PublishRefused(f"Upload {import_source_id} is not known.", status_code=404)

    if import_source.use_case_id != db_project.use_case_id:
        raise PublishRefused(
            f"Upload {import_source_id} belongs to another use case. "
            "Publish the model there instead."
        )

    if import_source.building_node_id != db_project.building_node_id:
        raise PublishRefused(
            f"Upload {import_source_id} belongs to another building. "
            "Remove it there and publish the model here instead."
        )

    if import_source.trade != trade:
        raise PublishRefused(
            f"Upload {import_source_id} is filed under '{import_source.trade}', "
            f"the file was uploaded under '{trade}'. Upload it under that discipline."
        )

    try:
        return await rename_import_source(session, import_source_id, filename)
    except ImportSourceNameTaken as taken:
        raise PublishRefused(str(taken)) from taken


def _report_left_out(parser: IfcGraphParser):
    """Log what the guideline and the ontologies had no name for.

    Returns:
        ``(what, count)`` for the client, in German.
    """
    unclassified = Counter(parser.unclassified)
    properties = Counter(parser.unresolved_properties)
    relations = Counter(parser.unresolved_relations)

    for ifc_type, count in unclassified.most_common():
        logger.warning(
            "Left out %d %s element(s) with their edges: no guideline classifies them.",
            count, ifc_type,
        )
    for (ifc_type, property_set, name), count in properties.most_common():
        logger.warning(
            "Left out %s.%s on %d %s element(s): the guideline has no such property.",
            property_set, name, count, ifc_type,
        )
    for relation, count in relations.most_common():
        logger.warning(
            "Left out %d %s edge(s) %s -> %s: no ontology has a property for the pair.",
            count, relation.ifc_relation, relation.subject_class, relation.object_class,
        )

    return [
        ("Elemente ohne Guideline-Klasse", sum(unclassified.values())),
        ("Werte ohne Guideline-Property", sum(properties.values())),
        ("Beziehungen ohne Ontologie-Property", sum(relations.values())),
    ]


@app.post("/publish/", response_model=FilePublishResponse, responses={
    500: {"model": ErrorResponse}
})
async def publish_file(
    filename: str,
    client_id: str = Query(...),
    import_source_id: str | None = Query(
        None,
        description="The upload to replace. Left out, the file is matched by name and a "
                    "new upload is started if none carries it yet.",
    ),
    caller: Caller = Depends(calling_user),
    assigned: AssignedUseCases = Depends(assigned_use_cases),
):
    """
    Publish an IFC file: parse it, send its elements as graph events, archive the file.

    The graph is where the elements live; the archived file is there for what the graph
    does not carry - the geometry. RoomBooking draws floor plans and routes from it, so
    the latest version of every upload is kept in the IFC bucket and announced on
    ``IfcFileArchive.TOPIC`` (see src/ifc_file_archive.py). Older versions are dropped,
    so the bucket never disagrees with the graph about which model is current. The
    upload row (its name, its building, its discipline) stays, because that is what
    makes a replacement a replacement.

    The archived version is also a node of the upload: a file reference
    (``mont:IfcFileResource``, see src/file_reference.py) about its IfcProject, which is
    how a viewer finds the file from the graph. So the file is stored first, the graph
    delivered with the reference to it, and the announcement carries the reference's
    GUID as ``FileNodeId``.

    Naming an ``import_source_id`` replaces that upload: the model is diffed against
    what it delivered last time and whatever is no longer in it is withdrawn from the
    graph. The file may be called something else than before - the name is an attribute
    of the upload, not its identity.

    Needs the write right on IFC files in the use case of the building, and the app
    assigned to that use case.
    """
    try:
        logger.info(f"Publishing file: {filename}")
        await manager.send_message(client_id, 2, "Freigeben", "loading")

        # Checked before anything touches the file, so it is still there once they
        # have arrived: without a guideline no element has a classification, and
        # without an ontology no relation has a property. Both also have to have
        # caught up with the replay at startup; until then classes or properties
        # may be missing or belong to something that is about to be replaced.
        loading = [
            (kind, label) for kind, label, catalog in (
                ("guidelines", "Guidelines", guidelines),
                ("ontologies", "Ontologien", ontology),
            )
            if not catalog.is_caught_up
        ]
        if loading:
            error_msg = f"The {' and the '.join(kind for kind, _ in loading)} are still being read."
            logger.error(error_msg)
            await manager.send_message(
                client_id, 3,
                f"Fehler: Die {' und die '.join(label for _, label in loading)} werden noch geladen",
                "error",
            )
            return JSONResponse({"error": error_msg}, status_code=409)

        missing = [
            (kind, label) for kind, label, catalog in (
                ("guideline", "Guideline", guidelines),
                ("ontology", "Ontologie", ontology),
            )
            if catalog.is_empty
        ]
        if missing:
            error_msg = f"No {' and no '.join(kind for kind, _ in missing)} has been consumed yet."
            logger.error(error_msg)
            await manager.send_message(
                client_id, 3,
                f"Fehler: Es ist noch keine {' und keine '.join(label for _, label in missing)} geladen",
                "error",
            )
            return JSONResponse({"error": error_msg}, status_code=409)

        metadata = read_user_metadata(s3_client, IFC_TEMP_BUCKET_NAME, filename)
        # The version that is parsed below; the archive copies exactly this one.
        source_etag = s3_client.head_object(Bucket=IFC_TEMP_BUCKET_NAME, Key=filename)["ETag"]
        project_code = decode_metadata_value(metadata.get(META_PROJECT_NAME))
        trade = decode_metadata_value(metadata.get(META_TRADE)) or ""

        if not project_code:
            raise ValueError(f"Project name not found in metadata for file: {filename}")

        # Parse IFC file to GraphDataModel and publish to Kafka
        await manager.send_message(client_id, 3, "IFC wird geparst und an Kafka gesendet", "loading")

        # The temp bucket is the buffer between the upload that validated the file and
        # this call; nothing is copied anywhere permanent, and the object is dropped
        # below once its elements are on their way.
        temp_ifc_path = tempfile.NamedTemporaryFile(delete=False, suffix=".ifc").name
        published = False
        archived = False
        try:
            # Which building the upload belongs to, and with it which use case the nodes
            # are imported into. Resolved before parsing: without it there is nothing to
            # attach the model to, and parsing a large IFC only to discard it is waste.
            async with AsyncSessionLocal() as session:
                db_project = await _resolve_building(session, metadata, project_code, assigned)

            if not db_project:
                error_msg = f"Project '{project_code}' not found in database."
                logger.error(error_msg)
                await manager.send_message(
                    client_id, 3, f"Fehler: Gebäude '{project_code}' ist nicht bekannt", "error"
                )
                return JSONResponse({"error": error_msg}, status_code=404)

            try:
                caller.require(db_project.use_case_id, WRITE)
                await assigned.require(db_project.use_case_id)
            except HTTPException as denied:
                raise PublishRefused(denied.detail, denied.status_code) from denied

            s3_client.download_file(IFC_TEMP_BUCKET_NAME, filename, temp_ifc_path)

            # Parse IFC to GraphDataModel
            parser = IfcGraphParser(temp_ifc_path)
            graph_data_model = parser.to_graph_data_model(
                usecase_id=db_project.use_case_id, ontology=ontology, guidelines=guidelines
            )
            left_out = _report_left_out(parser)

            # The edge tying the parsed model to the building the platform already
            # knows. Only the edge - the building is a node this service learned
            # from the state topic and has nothing to say about.
            try:
                attachment = attachment_rule.attachment_for(
                    graph_data_model, db_project.building_node_id
                )
            except ValueError as no_project:
                raise PublishRefused(str(no_project), status_code=422) from no_project

            async with AsyncSessionLocal() as session:
                # Either the upload the client asked to replace, or the one that
                # carries this file name already. Both end up as a diff against what
                # that upload delivered last time; only the way of naming it differs.
                if import_source_id:
                    import_source = await _resolve_replacement(
                        session, import_source_id, db_project, filename, trade
                    )
                else:
                    import_source = await find_or_create_import_source(
                        session,
                        use_case_id=db_project.use_case_id,
                        building_node_id=db_project.building_node_id,
                        file_name=filename,
                        trade=trade,
                    )

                # Stored before the graph is delivered, because the upload's file
                # reference names the stored version. A failure is reported but does not
                # stop the publish: the file reference names the version stored last
                # time, which is still there, and publishing again re-archives.
                stored = None
                kept = None
                try:
                    stored = await ifc_archive.store(
                        import_source_id=import_source.id,
                        use_case_id=db_project.use_case_id,
                        building_node_id=db_project.building_node_id,
                        file_name=filename,
                        source_bucket=IFC_TEMP_BUCKET_NAME,
                        source_key=filename,
                        source_etag=source_etag,
                    )
                except IfcFileArchiveError as archive_error:
                    logger.error("Could not archive %s: %s", filename, archive_error)
                    kept = await ifc_archive.latest(
                        import_source_id=import_source.id,
                        use_case_id=db_project.use_case_id,
                        building_node_id=db_project.building_node_id,
                    )
                referenced = stored or kept

                try:
                    result = await delivery.deliver(
                        session,
                        use_case_id=db_project.use_case_id,
                        import_source_id=import_source.id,
                        graph_data_model=graph_data_model,
                        attachment=attachment,
                        trade=import_source.trade,
                        file_reference=FileReference(
                            import_source_id=import_source.id,
                            bucket=referenced.bucket,
                            object_key=referenced.object_key,
                            etag=referenced.etag,
                            trade=import_source.trade or "",
                            file_name=filename,
                        ) if referenced else None,
                    )
                except GraphDeliveryMayHaveOccurred:
                    # Publishing may have named the new version before delivery failed.
                    raise
                except Exception:
                    # Delivery failed before publication: nothing names the new version.
                    if stored:
                        await ifc_archive.discard(stored)
                    raise
            published = True

            # After the graph: the announcement carries the GUID of the file reference.
            # A failure here is reported but does not undo the publish. The new version
            # stays - the graph's file reference names it - next to the one last
            # announced; the next successful publish drops both. Not archived or not
            # announced: the temp object stays (see finally), so publishing again works.
            archived = stored is not None
            if stored:
                try:
                    await ifc_archive.announce(
                        stored,
                        import_source_id=import_source.id,
                        use_case_id=db_project.use_case_id,
                        building_node_id=db_project.building_node_id,
                        project_code=project_code,
                        trade=import_source.trade or "",
                        file_name=filename,
                        file_node_id=result.file_node_id,
                    )
                except IfcFileArchiveError as archive_error:
                    archived = False
                    logger.error("Published %s, but could not announce it: %s", filename, archive_error)

            logger.info(
                "Published %d node(s) and %d relation(s) of file '%s' as batch %s to use case "
                "%s (building %s); %d node(s) and %d relation(s) are no longer in it.",
                result.node_count, result.relation_count, filename, result.batch_id,
                db_project.use_case_id, db_project.building_node_id,
                result.withdrawn_node_count, result.withdrawn_relation_count,
            )
            await manager.send_message(
                client_id, 3,
                f"{result.node_count} Knoten an Kafka gesendet"
                + (f", {result.withdrawn_node_count} entfernt"
                   if result.withdrawn_node_count else "")
                + (f", {result.withdrawn_relation_count} Beziehungen entfernt"
                   if result.withdrawn_relation_count else "")
                + "".join(f", {count} {what} ausgelassen" for what, count in left_out if count)
                + ("" if archived else " - Modell konnte nicht archiviert werden"),
                "success",
            )
        except PublishRefused as refused:
            logger.warning("Publish of '%s' refused: %s", filename, refused)
            await manager.send_message(client_id, 3, f"Fehler: {refused}", "error")
            return JSONResponse({"error": str(refused)}, status_code=refused.status_code)
        except Exception as publish_error:
            logger.exception("Error parsing IFC or publishing to Kafka: %s", publish_error)
            await manager.send_message(
                client_id, 3, f"Fehler beim Freigeben: {publish_error}", "error"
            )
            return JSONResponse({"error": f"Publish failed: {publish_error}"}, status_code=500)
        finally:
            if os.path.exists(temp_ifc_path):
                os.remove(temp_ifc_path)

            # Dropped only once the publish and the archive went through. The object is
            # the only copy of the model, so a failed publish or archive keeps it for a
            # retry; the bucket's expiry takes care of what is never retried.
            if published and archived:
                try:
                    s3_client.delete_object(Bucket=IFC_TEMP_BUCKET_NAME, Key=filename)
                except ClientError as removal_error:
                    logger.warning("Could not drop the temporary object %s: %s", filename, removal_error)

        return JSONResponse(FilePublishResponse(
            message="IFC file published successfully",
            file_url=""
        ).dict())

    except ClientError as e:
        return JSONResponse({"error": f"S3 error: {str(e)}"}, status_code=500)
    except Exception as e:
        return JSONResponse({"error": f"An unexpected error occurred: {str(e)}"}, status_code=500)
    

###############################################################################
# File List Endpoint
###############################################################################

# The file list is gone with the files. Nothing is stored any more, so a listing
# would only ever report the objects still waiting between an upload and its
# publish - which is not a list anybody needs. What was published is in
# /imports, which is about models rather than about objects in a bucket.

@app.get("/ids-files/", responses={
    200: {"content": {"application/json": {}}},
    500: {"model": ErrorResponse}
})
async def get_ids_files(trades: List[str] = [], phases: List[str] = []):
    """
    Retrieve all IDS files from the object store, zip them, encode as Base64, and send as JSON.
    """
    try:
        # Create an in-memory zip file
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
            for object_name in list_object_names(IDS_BUCKET_NAME):
                # Extract trade and phase from the filename
                match = re.match(r".*_(\w+)_phase(\w+)\.ids$", object_name)
                if match:
                    trade = match.group(1)
                    phase = match.group(2)
                    logger.info(f"Processing IDS file: {object_name} with trade: {trade} and phase: {phase}")

                    # Filter based on trades and phases
                    if (not trades or trade in trades) and (not phases or phase in phases):
                        # Retrieve the file content
                        data = read_object(IDS_BUCKET_NAME, object_name)

                        # Add the file to the zip archive
                        zip_file.writestr(object_name, data)
    
        # Encode the ZIP file as Base64
        zip_buffer.seek(0)
        zip_base64 = base64.b64encode(zip_buffer.getvalue()).decode("utf-8")

        # Return the Base64-encoded ZIP as JSON
        return JSONResponse({"zip_file": zip_base64, "file_name": "ids_files.zip"})

    except ClientError as e:
        return JSONResponse({"error": f"S3 error: {str(e)}"}, status_code=500)
    except Exception as e:
        return JSONResponse({"error": f"An unexpected error occurred: {str(e)}"}, status_code=500)