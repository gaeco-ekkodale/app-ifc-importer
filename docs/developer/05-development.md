# Development

Running the whole package with `start.bat` is in the [README](../../README.md#develop-locally).

## Server alone

```bash
cd Server
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
# KEYCLOAK_CLIENT_ID=app-ifc-importer, KEYCLOAK_CLIENT_SECRET=<secret of _docker/.env>,
# KAFKA_TOKEN_ENDPOINT=http://localhost:9345/realms/gaeco/protocol/openid-connect/token,
# optionally ENVIRONMENT=Development (no token and rights check)
uvicorn app:app --host 0.0.0.0 --port 4000      # Swagger /swagger, ReDoc /redoc
```

The service does not start without `KEYCLOAK_CLIENT_ID`, `KEYCLOAK_CLIENT_SECRET` and
`KAFKA_TOKEN_ENDPOINT`. The client exists in Keycloak once a labelled container of the app has run
against the PlatformConfig Server in local mode.

## Client alone

```bash
cd Client
cp .env.example .env
npm ci
npm run dev        # http://localhost:3000/ifc-uploader
```

`StandaloneApp.tsx` logs in with its own Keycloak client `app-ifc-importer-client`, which needs an
audience mapper for `app-ifc-importer`; create it once as described in
[own Keycloak client](https://github.com/gaeco-ekkodale/gaeco/blob/main/docs/developer/keycloak/own-keycloak-client.md).
The API client in `src/api/` is generated from the server's OpenAPI document
(`openapi-typescript-codegen`).

## Tests

```bash
cd Server
pytest tests/ -v
```

No broker, database or object storage is needed. Tests marked `integration` parse
`demodata/wall-with-opening-and-window.ifc`. The client has no unit tests; `npm run lint` and
`npm run build` check it.
