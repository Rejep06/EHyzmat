#!/usr/bin/env python3
"""Build the additive taxi checkout OpenAPI; does not alter OpenAPI 0.11.0."""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
S = {}

def obj(properties, required=None, **extra):
    return {"type": "object", "properties": properties, "required": list(properties) if required is None else required,
            "additionalProperties": False, **extra}

def ref(name):
    return {"$ref": f"#/components/schemas/{name}"}

UUID = {"type": "string", "format": "uuid"}
TIME = {"type": "string", "format": "date-time"}
MONEY = {"type": "integer", "minimum": 0, "maximum": 10**12}
INTEGER = {"type": "integer", "minimum": 0}
MODE = {"type": "string", "enum": ["URGENT", "STANDARD"]}
S["Point"] = obj({"latitude": {"type": "number", "minimum": -90, "maximum": 90},
    "longitude": {"type": "number", "minimum": -180, "maximum": 180},
    "address": {"type": "string", "maxLength": 300}, "landmark": {"type": "string", "maxLength": 300}},
    ["latitude", "longitude"])
S["QuoteInput"] = obj({"city_id": UUID, "category_id": UUID, "pickup": ref("Point"), "dropoff": ref("Point")})
S["FareRules"] = obj({key: INTEGER for key in (
    "base_minor", "per_km_minor", "per_minute_minor", "minimum_minor", "maximum_minor", "rounding_minor",
    "offer_floor_bps", "offer_ceiling_bps", "quote_seconds", "urgent_search_seconds", "standard_search_seconds",
    "invitation_seconds", "offer_seconds", "max_distance_m")})
S["Detail"] = obj({"pickup": ref("Point"), "dropoff": ref("Point"),
    "passenger_count": {"type": "integer", "minimum": 1, "maximum": 8, "default": 1},
    "luggage_count": {"type": "integer", "minimum": 0, "maximum": 20, "default": 0},
    "comment": {"type": "string", "maxLength": 800}}, ["pickup", "dropoff"])
S["BookingInput"] = obj({"city_id": UUID, "category_id": UUID, "quote_id": UUID,
    "service_area_id": {**UUID, "nullable": True}, "ride_mode": {**MODE, "default": "URGENT"},
    "detail": ref("Detail"), "terms": obj({"amount_minor": MONEY, "currency": {"type": "string", "enum": ["TMT"], "default": "TMT"}}, []),
    "custom_fields": {"type": "object"}}, ["city_id", "category_id", "quote_id", "detail"])
S["Receipt"] = obj({"order_id": UUID, "status_version": {"type": "integer", "minimum": 1}, "replayed": {"type": "boolean"}})
S["Tariff"] = obj({"id": UUID, "city_id": UUID, "category_id": UUID, "version": {"type": "integer", "minimum": 1},
    "enabled": {"type": "boolean"}, "rules": ref("FareRules"), "reason": {"type": "string"}, "created_at": TIME})
S["TariffInput"] = obj({"enabled": {"type": "boolean"}, "rules": ref("FareRules"),
    "reason": {"type": "string", "minLength": 5, "maxLength": 500}})
S["TariffPage"] = obj({"current": {"allOf": [ref("Tariff")], "nullable": True},
    "history": {"type": "array", "items": ref("Tariff"), "maxItems": 20}})
S["TariffReceipt"] = obj({"tariff": ref("Tariff"), "replayed": {"type": "boolean"}})
S["Quote"] = obj({"quote_id": UUID, "tariff_id": UUID, "tariff_version": {"type": "integer", "minimum": 1},
    "city_id": UUID, "category_id": UUID, "currency": {"type": "string", "enum": ["TMT"]},
    "recommended_amount_minor": MONEY, "minimum_offer_minor": MONEY, "maximum_offer_minor": MONEY,
    "rounding_minor": {"type": "integer", "minimum": 1}, "distance_m": INTEGER, "duration_seconds": INTEGER,
    "traffic_aware": {"type": "boolean", "enum": [False]}, "breakdown": obj({key: MONEY for key in (
        "base_minor", "distance_minor", "time_minor", "minimum_and_rounding_minor")}),
    "rules": ref("FareRules"), "dataset_version": {"type": "string"}, "route_computed_at": TIME,
    "server_time": TIME, "expires_at": TIME, "route": {"type": "object", "description": "OSRM geometry in longitude,latitude order; not a pickup ETA."},
    "modes": {"type": "array", "items": MODE}, "default_mode": MODE})
S["Checkout"] = obj({"order_id": UUID, "status": {"type": "string"}, "status_version": {"type": "integer", "minimum": 1},
    "server_time": TIME, "ride_mode": {**MODE, "nullable": True}, "search_expires_at": {**TIME, "nullable": True},
    "search_remaining_seconds": INTEGER, "search_expired": {"type": "boolean"},
    "requires_client_confirmation": {"type": "boolean"},
    **{key: {**MONEY, "nullable": True} for key in ("recommended_amount_minor", "initial_amount_minor", "minimum_offer_minor", "maximum_offer_minor", "rounding_minor")},
    **{key: {**INTEGER, "nullable": True} for key in ("tariff_version", "distance_m", "duration_seconds")},
    "price_source": {"type": "string", "nullable": True, "enum": ["SERVER", "CLIENT", None]},
    "traffic_aware": {"type": "boolean", "enum": [False]}, "offer_seconds": INTEGER})
S["Error"] = obj({"error": obj({"code": {"type": "string"}, "message": {"type": "string"},
    "fields": {"type": "object"}, "request_id": UUID, "retryable": {"type": "boolean"}})})

key = {"name": "Idempotency-Key", "in": "header", "required": True, "schema": UUID}
etag = {"name": "If-Match", "in": "header", "required": True, "schema": {"type": "string", "pattern": '^"[0-9]+"$'}}
csrf = {"name": "X-CSRFToken", "in": "header", "required": True, "schema": {"type": "string"}}
paths = {}
def op(path, method, operation, response, request=None, parameters=None, admin=False, public=False, description=""):
    code = "201" if method == "post" else "200"
    responses = {code: {"description": "Success. Monetary values are integer TMT minor units (100 = 1 TMT).",
        "content": {"application/json": {"schema": ref(response)}}}}
    for status in (400, 401, 403, 404, 409, 412, 422, 429, 503):
        responses[str(status)] = {"description": "Request rejected; inspect error.code. Never substitute a straight-line fare.",
            "content": {"application/json": {"schema": ref("Error")}}}
    item = {"operationId": operation, "security": [] if public else [{"adminSession" if admin else "bearerAuth": []}],
        "description": description, "responses": responses}
    params = list(parameters or [])
    for name in ("order_id", "city_id", "category_id"):
        if "{" + name + "}" in path:
            params.insert(0, {"name": name, "in": "path", "required": True, "schema": UUID})
    if params: item["parameters"] = params
    if request: item["requestBody"] = {"required": True, "content": {"application/json": {"schema": ref(request)}}}
    if request == "BookingInput" or response in {"TariffPage", "TariffReceipt"}:
        responses[code]["headers"] = {"ETag": {"schema": {"type": "string"}, "description": "Quoted current version."}}
    paths.setdefault(path, {})[method] = item

op("/api/v1/taxi/quotes", "post", "createTaxiQuote", "Quote", "QuoteInput", description="Single-use owner-bound quote for two points in the same approved city. No order is created. Requires an enabled city/category tariff and working road router.")
op("/api/v1/taxi/bookings", "post", "bookTaxi", "Receipt", "BookingInput", [key], description="Atomically consume quote, create and publish one taxi order. Omitted amount uses server recommendation. Retry identical body/key after lost response. URGENT assigns the first eligible accepter at customer price. STANDARD requires explicit selection of driver offer. No scheduled reservations here.")
op("/api/v1/orders/{order_id}/taxi-checkout", "get", "getTaxiCheckout", "Checkout", description="Authorised participant projection; use server_time and monotonic elapsed time, not device wall-clock. Always refresh main order after an event or 412.")
op("/api/v1/admin/orders/{order_id}/taxi-checkout", "get", "adminTaxiCheckout", "Checkout", admin=True)
admin_path = "/api/v1/admin/taxi/cities/{city_id}/categories/{category_id}/tariff"
op(admin_path, "get", "getCityTaxiTariff", "TariffPage", admin=True)
op(admin_path, "post", "reviseCityTaxiTariff", "TariffReceipt", "TariffInput", [key, etag, csrf], admin=True,
   description="Scoped catalog.categories.manage permission and recent MFA required. Append-only revision; disabled stops new quotes/bookings, does not change existing agreements. If no version exists, If-Match is quoted 0.")
contract = {"openapi": "3.0.3", "info": {"title": "Hyzmat Taxi Checkout Extension", "version": "1.0.0",
    "description": "Stage 11 additive contract. Existing order/offer/accept/cancel APIs remain in OpenAPI 0.11.0. IMPORTANT: production rejects legacy unquoted taxi creation. Update the customer app to /taxi/bookings before enabling traffic."},
    "paths": paths, "components": {"schemas": S, "securitySchemes": {
        "bearerAuth": {"type": "http", "scheme": "bearer"},
        "adminSession": {"type": "apiKey", "in": "cookie", "name": "sessionid"}}}}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = json.dumps(contract, ensure_ascii=False, indent=2) + "\n"
    for target in (ROOT / "contracts/taxi-checkout-openapi.json", ROOT / "backend/hyzmat/taxi/checkout-openapi.json"):
        if args.check:
            if not target.exists() or target.read_text() != text:
                raise SystemExit(f"Contract drift: {target.relative_to(ROOT)}")
        else:
            target.write_text(text)
    print("Taxi checkout contract copies match.")

if __name__ == "__main__":
    main()
