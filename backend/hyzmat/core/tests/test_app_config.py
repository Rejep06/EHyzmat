from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from hyzmat.core.capabilities import Capability, Reason, decisions_for


class AppConfigTests(TestCase):
    @override_settings(
        HYZMAT_SMS_BACKEND="disabled",
        HYZMAT_COMMUNICATIONS_LOCAL_STORAGE=False,
        HYZMAT_JOBS_CV_LOCAL_STORAGE=False,
        HYZMAT_CASE_EVIDENCE_LOCAL_STORAGE=False,
        HYZMAT_PUSH_BACKEND="disabled",
        HYZMAT_CALL_TURN_SECRET="",
        SECRET_KEY="secret-never-returned",
        ADMIN_MFA_KEY="mfa-key-never-returned",
    )
    def test_only_public_configuration_is_returned_and_pending_features_are_off(self):
        response = self.client.get("/api/v1/app-config?client_type=executor&client_version=1.0.0")

        self.assertEqual(response.status_code, 200)
        config = response.json()
        self.assertEqual(config["api_version"], 1)
        self.assertEqual(config["client_type"], "executor")
        self.assertIsNone(config["min_supported_version"])
        self.assertFalse(config["upgrade_required"])
        self.assertEqual(set(config["capability_codes"]), set(Capability))
        for flag in (
            "platform_subscription_sales_enabled",
            "executor_paid_access_enforced",
            "job_paid_postings_enforced",
            "job_paid_promotions_enabled",
            "insurance_new_enrollment_enabled",
        ):
            self.assertFalse(config["feature_flags"][flag])
        for feature in (
            "audio_calls",
            "mobile_otp",
            "order_photos",
            "job_cv_uploads",
            "case_evidence_uploads",
            "test_push",
        ):
            self.assertFalse(config["features"][feature])
        self.assertTrue(config["features"]["orders"])
        self.assertTrue(config["features"]["taxi_tracking"])
        self.assertTrue(config["features"]["chat"])
        self.assertTrue(config["features"]["event_stream"])
        self.assertTrue(config["features"]["appointments"])
        self.assertTrue(config["features"]["job_board"])
        self.assertTrue(config["features"]["complaints"])
        self.assertTrue(config["features"]["reviews"])
        self.assertTrue(config["feature_flags"]["job_new_postings_enabled"])
        self.assertTrue(config["feature_flags"]["appointment_booking_enabled"])
        self.assertEqual(
            config["order_workflows"], ["APPOINTMENT", "DELIVERY", "HOME_SERVICE", "TAXI"]
        )

        self.assertNotIn("never-returned", response.content.decode())

    def test_etag_works_for_each_representation(self):
        url = "/api/v1/app-config"
        first = self.client.get(url)
        self.assertEqual(first.status_code, 200)

        unchanged = self.client.get(url, headers={"If-None-Match": first["ETag"]})
        self.assertEqual(unchanged.status_code, 304)
        self.assertEqual(unchanged.content, b"")
        self.assertEqual(unchanged["ETag"], first["ETag"])

        other = self.client.get(
            f"{url}?client_type=admin", headers={"If-None-Match": first["ETag"]}
        )
        self.assertEqual(other.status_code, 200)
        self.assertNotEqual(other["ETag"], first["ETag"])
        self.assertEqual(other.json()["config_version"], first.json()["config_version"])

    def test_capabilities_require_authentication(self):
        response = self.client.get("/api/v1/me/capabilities")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "AUTH_REQUIRED")


class CapabilityPolicyTests(TestCase):
    @patch("hyzmat.executors.services.has_active_service", return_value=True)
    @patch("hyzmat.executors.services.has_verified_identity", return_value=True)
    @patch("hyzmat.access_control.authorization.restricted_actions", return_value=set())
    def test_standard_is_free_but_does_not_grant_purchases_coverage_or_pending_routes(
        self, _restrictions, identity, _service
    ):
        user = get_user_model().objects.create(phone="+99365127889")
        by_code = {decision.code: decision for decision in decisions_for(user)}
        self.assertTrue(by_code[Capability.STANDARD_ACCESS].allowed)
        self.assertTrue(by_code[Capability.ORDERS_ACCEPT].allowed)
        self.assertEqual(by_code[Capability.CLAIMS].reason, Reason.PROTECTION_NOT_CONFIRMED)
        self.assertEqual(by_code[Capability.BILLING].reason, Reason.BILLING_DISABLED)

        identity.return_value = False
        by_code = {decision.code: decision for decision in decisions_for(user)}
        self.assertEqual(by_code[Capability.STANDARD_ACCESS].reason, Reason.VERIFICATION_REQUIRED)

        user.status = user.Status.SUSPENDED
        by_code = {decision.code: decision for decision in decisions_for(user)}
        self.assertEqual(by_code[Capability.STANDARD_ACCESS].reason, Reason.ACCOUNT_RESTRICTED)
