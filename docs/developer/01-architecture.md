# Architecture

The IFC Importer is one gaeco app with the identity `app-ifc-importer`: a Python server (FastAPI,
IfcOpenShell, ifctester) with its own PostgreSQL, and a React micro-frontend (module `./App`) in the
PluginHost. Files live in the platform's S3 storage (SeaweedFS). How an app reads and writes the graph
in general: [writing an app](https://github.com/gaeco-ekkodale/gaeco/tree/main/docs/developer/modules).

```text
 Plugin ──REST, WebSocket──► ifc-importer-server ──► S3: ifc-temp, ids-files, report-files, ifc-files
                                │      ▲    └──────► PostgreSQL: uploads, node ids, building list
                                │      └── state topics of the assigned use cases, guidelines,
                                ▼          ontologies, use cases, access rights
   inbox ekkodale.gaeco.graph.inbox.app-ifc-importer ──► Event Router
   ekkodale.gaeco.app-ifc-importer.public.files ──► IFClite, iLEEN, RoomBooking, …
```

## Parts

| Path | Content |
| --- | --- |
| `Server/app.py` | FastAPI application: upload, publish, IDS download, WebSocket, wiring |
| `Server/src/ifc_graph_parser.py` | IFC → `GraphDataModel`, classified by the guidelines, edges named by the ontologies |
| `Server/src/building_attachment.py` | the edges from the building to the model's `IfcBuilding`s |
| `Server/src/import_delivery.py`, `graph_writer.py` | node ids, the snapshot batch of an upload, the inbox producer |
| `Server/src/file_reference.py`, `ifc_file_archive.py` | the upload's `mont:IfcFileResource` node; archived files and the file topic |
| `Server/src/state_reader.py` | state topics → building list |
| `Server/src/replay_consumer.py`, `*_consumer.py` | in-memory readers of the guideline, ontology and use case topics |
| `Server/src/access_rights.py`, `assigned_use_cases.py` | rights per use case, the use cases assigned to the app |
| `Server/src/ids_validator.py`, `object_storage.py`, `connection_manager.py` | IDS check, S3 client, WebSocket progress |
| `Server/src/routes/`, `features/` | `/imports`, `/projects`, `/use-cases`; uploads and node ids, state rows, building list |
| `Client/` | React, Vite, Module Federation, Material UI, Tailwind |

## Upload

`POST /upload/?use_case_id&building_node_id&trade&client_id…`:

1. Accept only `.ifc`; store the file in `ifc-temp` with use case, building and discipline as object
   metadata. Unreleased uploads expire after 7 days.
2. IDS check with `ifctester` against the IDS files in `ids-files` whose name contains the discipline
   (e.g. `…_architektur_phase31.ids`); without one the check is skipped.
3. Reports (HTML, and BCF on failure) go to `report-files`, handed out as presigned URLs valid for 7 days.
4. Progress and results go to the client over the WebSocket `/ws/{client_id}`.

## Publish

`POST /publish/` (optionally `import_source_id` to replace an upload):

1. Wait until guidelines and ontologies are caught up and one of each was consumed (else 409).
2. Resolve the building in the upload's use case.
3. Parse the IFC: nodes classified and keyed by the guidelines, edges named by the ontologies; what
   neither knows is left out, logged and counted in the WebSocket message.
4. Add the edges from the building to the model's `IfcBuilding`s
   (`http://gaeco.example.org/links#BuildingHasIfcBuilding`).
5. Find or create the upload (import source).
6. Archive the model in `ifc-files` under `{use case}/{building}/{upload}/{uuid}.ifc`.
7. Deliver: assign node ids, write one snapshot batch with every node, the file reference, every edge
   and the building edge, in one Kafka transaction. If it is not committed, the archived version is
   dropped and nothing is visible.
8. Announce the file on `ekkodale.gaeco.app-ifc-importer.public.files`, then drop older versions. A
   failure here is reported; the publish stands.

`DELETE /imports/{id}` writes an empty snapshot of the upload, the tombstone of its file and drops its
stored versions. `GET /imports/{id}/file` streams the current version.

## Client

One Module Federation remote (`assets/remoteEntry.js`, module `./App`). The runtime values
`VITE_API_URL`, `VITE_SERVER_SOCKET_URL` and `VITE_MOUNT_PATH` are built in as placeholders and replaced
at container start. The list of released models selects the file reference in the host (`select`), so
viewers of the viewer bar can show the model, and opens the file in the host's `FileViewer`.
