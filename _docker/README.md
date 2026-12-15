# IFC Importer

Validates IFC (BIM) models against their IDS and publishes them into gaeco: every element
becomes a node of the graph, attached to the building it was uploaded for. A Python server and
the plugin "IFC Importer" in the shell.

## What it needs

- The platform with the event router, the PlatformConfig Server and SeaweedFS (`S3_*`).
- A use case that may write the IFC classifications, `mont#IfcFileResource` and the edge from the
  building to the model's `IfcBuilding` (`BuildingHasIfcBuilding`), and that may read buildings and
  portfolios. The admin grants these
  rights; the importer only lists the buildings of the use cases it can read.
- The guidelines and ontologies of IFC 4.3 ([gaeco](https://github.com/gaeco-ekkodale/gaeco)). The package brings only its own model,
  `gaeco/mont-ifcfile.ttl` and `gaeco/mont-ifcfile.guideline`; `mont` itself is part of the core.

## What it provides

- The app `app-ifc-importer` (its Keycloak client), writing into `ekkodale.gaeco.graph.inbox.app-ifc-importer`.
- The topic `ekkodale.gaeco.app-ifc-importer.public.files`: where the file of every published model is, for
  IFClite, iLEEN, RoomBooking and other apps. Its format:
  [docs/developer/06-ifc-file-topic.md](https://github.com/gaeco-ekkodale/app-ifc-importer/blob/main/docs/developer/06-ifc-file-topic.md).

Documentation: https://github.com/gaeco-ekkodale/app-ifc-importer/tree/main/docs
