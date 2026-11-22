# Additive geographic API

Existing Stage 9 OpenAPI: `contracts/openapi.yaml` 0.11.0, unchanged.
Geo API: `contracts/geo-openapi.json` 1.0.0; runtime `/api/v1/geo/openapi`.
Authoritative geo schema: `backend/hyzmat/geo/openapi.json`.
Generated admin types: `admin/src/geo/contract.ts` (`npm run geo:generate`, `geo:check`).

Mobile client code is not included. Integrate authenticated route/search/reverse/coverage endpoints explicitly.
Treat `road_eta_seconds` on rider tracking as a static estimate without live traffic. Road route distance is on the dedicated route response, not added to the old tracking shape.
Coordinate UI is lat/lon by name; GeoJSON is lon/lat. Do not send provider URLs/tokens to the client.
Do not calculate a fare or authorize a service area solely from a diagnostic route result.
See `docs/production/GEO_TURKMENISTAN_RU.md` and `VALIDATION_RU.md`.
