from io import StringIO

import yaml
from django.core.management import call_command
from django.test import TestCase
from jsonschema import Draft202012Validator, FormatChecker

from hyzmat.core.management.commands.export_openapi import CONTRACT_PATH


class OpenApiContractTests(TestCase):
    def test_checked_in_contract_matches_url_configuration_and_responses(self):
        call_command("export_openapi", check=True, stdout=StringIO())
        schema = yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["openapi"], "3.1.0")
        self.assertTrue(
            {"/health/live", "/health/ready", "/api/v1/app-config", "/api/v1/me/capabilities"}
            <= schema["paths"].keys()
        )
        operation_ids = [
            operation["operationId"]
            for path in schema["paths"].values()
            for operation in path.values()
        ]
        self.assertEqual(len(operation_ids), len(set(operation_ids)))

        for path, operation in (("/health/live", "healthLive"), ("/health/ready", "healthReady")):
            with self.subTest(path=path):
                get = schema["paths"][path]["get"]
                self.assertEqual(get["operationId"], operation)

                response = self.client.get(path, headers={"Accept": "text/html"})
                self.assert_matches_response(schema, get, response)

        response = self.client.get("/health/live")
        self.assert_matches_response(schema, schema["paths"]["/health/live"]["get"], response)

        response = self.client.get("/api/v1/app-config")
        self.assert_matches_response(schema, schema["paths"]["/api/v1/app-config"]["get"], response)

    def assert_matches_response(self, schema, operation, response):
        response_spec = operation["responses"][str(response.status_code)]
        body_spec = response_spec["content"]["application/json"]["schema"]
        Draft202012Validator({**schema, **body_spec}, format_checker=FormatChecker()).validate(
            response.json()
        )
        for header, header_spec in response_spec.get("headers", {}).items():
            self.assertIn(header, response)
            if "$ref" in header_spec:
                name = header_spec["$ref"].rsplit("/", 1)[1]
                header_spec = schema["components"]["headers"][name]
            Draft202012Validator(header_spec["schema"], format_checker=FormatChecker()).validate(
                response[header]
            )
