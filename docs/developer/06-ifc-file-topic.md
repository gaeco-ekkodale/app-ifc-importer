# IFC file topic

The IFC Importer publishes where the file of every released IFC model is, for apps that need the
geometry (IFClite, iLEEN, RoomBooking, BACtwin, bcfMaint). The graph carries the elements; this topic
carries the files.

| | |
|---|---|
| Topic | `ekkodale.gaeco.app-ifc-importer.public.files` |
| Writer | the IFC Importer, client `app-ifc-importer` (single writer) |
| Partitions | 1 |
| Cleanup | `compact`, `delete.retention.ms` = 7 days, `segment.ms` and `max.compaction.lag.ms` = 1 hour |
| Key | `<importSourceId>`: one upload (a GUID) |
| Upsert | `ce_type` = `IfcFileUpserted`, the full state of the upload's file |
| Delete | tombstone (empty value), `ce_type` = `IfcFileDeleted`, when the upload is removed |

The topic follows the rules of the platform's service topics
([modules guide, service topics](https://github.com/gaeco-ekkodale/gaeco/blob/main/docs/developer/modules/04-service-topics.md)):
CloudEvents headers (`ce_specversion`, `ce_type`, `ce_id`, `ce_source` = `app-ifc-importer`,
`ce_time`, `content-type` = `application/json` on an upsert), a PascalCase JSON body without null
properties, and only the latest message per key is guaranteed. The IFC Importer creates the topic with
these settings and corrects them at start. If it has to create the topic, it announces the latest file of
every upload again.

## Reading it

Every app may read it: the ACL on the prefix `ekkodale.gaeco.` (Read, Describe, DescribeConfigs) covers
it. Read it like any service topic
([modules guide, reading](https://github.com/gaeco-ekkodale/gaeco/blob/main/docs/developer/modules/03-reading.md)):

- `isolation.level=read_committed`; upsert by key, delete by key on a tombstone; take the upload id from
  the key.
- Skip a value under an unknown `ce_type` and unknown body properties.
- Catch up (read to the end of the committed data) before treating a missing upload as absent.

## `IfcFileUpserted`

| Property | Type | Meaning |
|---|---|---|
| `ImportSourceId` | string (GUID) | The upload; the same as the key. |
| `UseCaseId` | string (GUID) | The use case the upload was written through. |
| `BuildingNodeId` | string (GUID) | The building node the model is attached to. |
| `ProjectCode` | string | The building code at the time of the publish. |
| `Trade` | string | The discipline the model was uploaded under (`Architektur`, `Statik`, `Haustechnik`). |
| `Name` | string | The file name. |
| `Bucket` | string | The S3 bucket of the archived file (`ifc-files` unless configured). |
| `ObjectKey` | string | The object of the current version. Every version has a key of its own. |
| `Etag` | string | The ETag of that object. |
| `ContentType` | string | `application/x-step`. |
| `FileNodeId` | string (GUID), optional | The upload's file reference in the graph (`mont:IfcFileResource`). Absent when the upload has none. |

Example:

```json
{
  "ImportSourceId": "5d0b3c6e-2b8f-4a55-9d1e-0c3f4f1e9a77",
  "UseCaseId": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "BuildingNodeId": "0f3c5a41-9d2e-4c7b-8a16-b5e2d8c41f90",
  "ProjectCode": "B1",
  "Trade": "Architektur",
  "Name": "B1_ARC.ifc",
  "Bucket": "ifc-files",
  "ObjectKey": "3fa85f64-…/0f3c5a41-…/5d0b3c6e-…/6c1d….ifc",
  "Etag": "9b2cf535f27731c974343645a3985328",
  "ContentType": "application/x-step",
  "FileNodeId": "b7f0d6a2-6e1b-4f0e-8c55-3a2d1e0f9b44"
}
```

## Getting the file

- **From S3:** `Bucket` and `ObjectKey` on the platform's object store (`S3_ADDRESS`, SeaweedFS). The
  object of the latest message of a key exists: an older version is dropped only after the message of
  its successor was confirmed. An object named by an older message may be gone; skip it.
- **From the IFC Importer's API:** `GET /imports/{importSourceId}/file` streams the current version with
  the user's token. A plugin of another app needs `app-ifc-importer` in its `app.client.audiences`.

## In the graph

Every upload also delivers a node `https://gaeco.ekkodale.com/ontology/mont#IfcFileResource` with the
same file data as properties and the edge `mont:isAbout` to the upload's `IfcProject`. `FileNodeId`
names that node. The class and its properties ship with the package under `gaeco/mont-ifcfile.ttl` and
`gaeco/mont-ifcfile.guideline`.
