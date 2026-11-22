def add_common_headers(result, generator, request, public):
    result["components"].setdefault("headers", {})["RequestId"] = {
        "description": "Server-generated correlation ID.",
        "required": True,
        "schema": {"type": "string", "format": "uuid"},
    }
    for path, operations in result["paths"].items():
        for method, operation in operations.items():
            if method not in {"get", "post", "put", "patch", "delete"}:
                continue
            responses = operation["responses"]
            if (
                path.startswith("/api/v1/admin/")
                and method in {"post", "put", "patch", "delete"}
                and any("adminSession" in rule for rule in operation.get("security", []))
            ):
                parameters = operation.setdefault("parameters", [])
                if not any(
                    item.get("name") == "X-CSRFToken" and item.get("in") == "header"
                    for item in parameters
                ):
                    parameters.append(
                        {
                            "in": "header",
                            "name": "X-CSRFToken",
                            "required": True,
                            "description": "Masked CSRF token from the admin session flow.",
                            "schema": {"type": "string"},
                        }
                    )
                responses.setdefault(
                    "403",
                    {
                        "description": "CSRF validation or grant scope check failed.",
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/ErrorEnvelope"}
                            }
                        },
                    },
                )

            for response in responses.values():
                if "$ref" not in response:
                    response.setdefault("headers", {}).setdefault(
                        "X-Request-ID", {"$ref": "#/components/headers/RequestId"}
                    )
    return result
