<div align="center">
  <img src="https://raw.githubusercontent.com/gaeco-ekkodale/.github/main/assets/gaeco_logo_horizontal_color.png" width="200" alt="gaeco logo">

  # app-ifc-importer

  <em>Brings BIM models into the platform - an IFC file is validated against its IDS and becomes nodes and relations of a use case.</em>

  [![License](https://img.shields.io/badge/license-fair--code-blue.svg)](LICENSE.md)
  [![Version](https://img.shields.io/github/v/release/gaeco-ekkodale/app-ifc-importer)](../../releases)

  [gaeco-ekkodale Organization](https://github.com/gaeco-ekkodale) · [All Repos](https://github.com/orgs/gaeco-ekkodale/repositories)
</div>

---

gaeco (Graphs for Architecture, Engineering, Construction, Operations) is an event-driven microservice platform for BIM data management. It translates external building-industry standards (IFC, IBPDI, Brick Schema, ASHRAE 223 and others) into a shared, versioned classification and relationship model (Guideline + Ontology) and exposes consistent, graph-based building data (Instance) across use cases and departments — without forcing every consumer onto one rigid schema. Built for organizations managing building/portfolio data across disconnected departmental systems (construction, facilities management, leasing, accounting) that need automatic, reliable data propagation instead of manual, error-prone hand-offs.

> This project is licensed under the [Source Available](LICENSE.md). Source code is viewable and usable; commercial use is restricted.

---

## What it does

The IFC Importer takes an IFC model for a building of a use case, validates it against the IDS
(Information Delivery Specifications) of its discipline and, once the user releases it, publishes it
into the graph: every element becomes a node classified by the guidelines, every IFC relationship an
edge named by the ontologies, and the model is attached to the building. Each upload is one snapshot
batch in the app's inbox. The file itself is archived in the platform's S3 storage and announced on the
topic `ekkodale.gaeco.app-ifc-importer.public.files` for apps that need the geometry.

## How it runs

The IFC Importer is an app of the gaeco platform. Start the platform first
([quick start](https://github.com/gaeco-ekkodale/gaeco)); the AppOrchestrator installs the package in
`_docker/` (Python server, client, PostgreSQL, the model `gaeco/mont-ifcfile.*`) and the app appears
as **IFC Importer** in the menu. What the package needs: [_docker/README.md](_docker/README.md).

## Develop locally

Requirements: Docker, Python 3.15, Node 26, a running local gaeco platform with the PlatformConfig
Server in local mode.

Run `start.bat` in the repository root:

| Command | What it does |
| --- | --- |
| `start.bat 1 [channel]` | starts the app from images, uploads the models |
| `start.bat 2` | builds the images from local source, starts the app, uploads the models |
| `start.bat 3` | builds the images, starts nothing |
| `start.bat nobuild` | mode 1 with the tags in `_docker/.env` |
| `start.bat models` | only uploads the models in `_docker/gaeco/` |

The channel picks the images of mode 1: `1` latest-dev, `2` latest-test, `3` latest, `4` the tags in
`_docker/.env`. Modes 1 and 2 offer a clean start, which deletes the app's data. A missing
`_docker/.env` is created from `.env.example`.

| Service | Local address |
| --- | --- |
| App in the PluginHost | http://localhost:5000/ifc-uploader |
| Server (`ifc-importer-server`) | http://localhost:4000, Swagger `/swagger` |
| Client remote (`ifc-importer-client`) | http://localhost:3134 |
| PostgreSQL (`ifc-importer-postgres`) | localhost:5432 |

Tests: `pytest tests/ -v` in `Server/` (no broker or database needed); `npm run lint` and
`npm run build` in `Client/`.

## Documentation

- [docs/user/](docs/user/README.md): uploading, validating, releasing, replacing and removing models
- [docs/developer/](docs/developer/README.md): [architecture](docs/developer/01-architecture.md),
  [interfaces](docs/developer/02-interfaces.md), [data model](docs/developer/03-data-model.md),
  [configuration](docs/developer/04-configuration.md), [development](docs/developer/05-development.md)
- [docs/developer/06-ifc-file-topic.md](docs/developer/06-ifc-file-topic.md): the topic
  `ekkodale.gaeco.app-ifc-importer.public.files` for apps that read IFC files
- Platform: [user guide](https://github.com/gaeco-ekkodale/gaeco/tree/main/docs/user),
  [writing an app](https://github.com/gaeco-ekkodale/gaeco/tree/main/docs/developer/modules)

## License

[Source Available](LICENSE.md). Security: [SECURITY.md](SECURITY.md).
