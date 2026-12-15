# Configuration

Package variables (`_docker/.env.schema.yaml`; the AppOrchestrator asks for them, `.env.example` has
local defaults):

| Variable | Meaning |
| --- | --- |
| `KAFKA_ADDRESS`, `KEYCLOAK_URL`, `KEYCLOAK_SERVER_HOSTNAME`, `KEYCLOAK_REALM` | the platform: broker and Keycloak inside the Docker network, the issuer of the user tokens |
| `KEYCLOAK_CLIENT_SECRET` | secret of `app-ifc-importer`, generated; the platform creates the client with it (label `app.client.secret`) |
| `S3_ADDRESS`, `S3_ACCESS_KEY`, `S3_SECRET_KEY` | the platform's object storage |
| `DB_PASSWORD` | database password |
| `DOMAIN` | domain of the environment; the client calls the server at `ifc-importer.api.DOMAIN` |
| `MOUNT_ROUTE` | route of the menu entry (default `/ifc-uploader`) |
| `IMAGE_BASE_PATH`, `IFC_UPLOADER_SERVER_TAG`, `IFC_UPLOADER_CLIENT_TAG` | images |

Server environment:

| Variable | Meaning | Default |
| --- | --- | --- |
| `KEYCLOAK_CLIENT_ID`, `KEYCLOAK_CLIENT_SECRET` | the client `app-ifc-importer`; required | – |
| `KAFKA_ADDRESS` | broker | `localhost:9092` |
| `KAFKA_TOKEN_ENDPOINT` | token endpoint of the Kafka login (SASL/OAUTHBEARER, scope `kafka`); required | – |
| `KEYCLOAK_SERVER_URL`, `KEYCLOAK_REALM` | where the realm keys come from | `http://localhost:9345`, `gaeco` |
| `KEYCLOAK_AUTHORITY` | issuer expected in the tokens | `KEYCLOAK_SERVER_URL/realms/KEYCLOAK_REALM` |
| `ENVIRONMENT` | `Development` switches off the token and rights check (developer machine only) | production |
| `S3_ADDRESS`, `S3_ACCESS_KEY`, `S3_SECRET_KEY` | object storage; the address is also the base of the presigned report URLs | `http://localhost:8333`, `gaecoadmin`, `gaecoadmin` |
| `IFC_BUCKET_NAME`, `IFC_TEMP_BUCKET_NAME`, `IDS_BUCKET_NAME`, `REPORT_BUCKET_NAME` | buckets | `ifc-files`, `ifc-temp`, `ids-files`, `report-files` |
| `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` | PostgreSQL | `localhost`, `ifc-uploader-db` |
| `BUILDING_CLASSIFICATION`, `PORTFOLIO_CLASSIFICATION`, `IFC_PROJECT_CLASS_TYPE`, `IFC_BUILDING_CLASS_TYPE` | classes the building list and the building edge rely on | IBPDI 2.0, IFC 4.3 |

Topics, consumer groups and Kafka tuning are fixed in `Server/src/kafka_settings.py`.

IDS files are read from the bucket `ids-files`; the discipline is matched in the file name
(`<name>_<discipline>_phase<n>.ids`, e.g. `…_architektur_phase31.ids`). `Server/IDS/architektur.ids` is
an example.
