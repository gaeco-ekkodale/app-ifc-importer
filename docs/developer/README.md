# IFC Importer for developers

The IFC Importer is one gaeco app with the identity `app-ifc-importer`: a Python server (FastAPI,
IfcOpenShell, ifctester) with its own PostgreSQL, and a React micro-frontend in the PluginHost. It checks
IFC models against IDS, writes their elements into the graph and announces the files on a topic of its own.

1. [Architecture](01-architecture.md): parts, upload, publish, client
2. [Interfaces](02-interfaces.md): the inbox batches, topics read, rights per endpoint
3. [Data model](03-data-model.md): from IFC to nodes and edges, node identities, the database tables
4. [Configuration](04-configuration.md): package variables, server environment, IDS files
5. [Development](05-development.md): server and client alone, tests
6. [IFC file topic](06-ifc-file-topic.md): `ekkodale.gaeco.app-ifc-importer.public.files` for apps that read IFC files
