from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db.models import OuterRef
from django.test import TestCase
from django.utils import timezone

from hyzmat.access_control.authorization import (
    has_permission,
    is_restricted,
    restricted_actions,
    restricted_user_exists,
    scoped_queryset,
)
from hyzmat.access_control.models import Action, Permission, Restriction, Role, RoleGrant, Scope

USER_PHONE = "+99365123456"


class PermissionScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(USER_PHONE)
        cls.region_one, cls.region_two, cls.category_one, cls.category_two = [
            uuid4() for _ in range(4)
        ]
        cls.rule_one = Scope.objects.create(region_id=cls.region_one, category_id=cls.category_one)
        cls.rule_two = Scope.objects.create(region_id=cls.region_two, category_id=cls.category_two)
        cls.cross_one = Scope.objects.create(region_id=cls.region_one, category_id=cls.category_two)
        cls.cross_two = Scope.objects.create(region_id=cls.region_two, category_id=cls.category_one)
        cls.action = Action.EXECUTOR_SERVICE_REVIEW
        permission = Permission.objects.create(code=cls.action)
        for scope in (cls.rule_one, cls.rule_two):
            grant = RoleGrant.objects.create(user=cls.user, role=Role.SUPPORT, scope=scope)
            grant.permissions.add(permission)

    def visible_scopes(self):
        return set(
            scoped_queryset(
                Scope.objects.all(),
                self.user,
                self.action,
                region_field="region_id",
                category_field="category_id",
            ).values_list("id", flat=True)
        )

    def test_region_and_category_rules_never_form_a_cross_product(self):
        self.assertTrue(
            has_permission(
                self.user, self.action, region_id=self.region_one, category_id=self.category_one
            )
        )
        self.assertFalse(
            has_permission(
                self.user, self.action, region_id=self.region_one, category_id=self.category_two
            )
        )
        self.assertFalse(has_permission(self.user, self.action, region_id=self.region_one))
        self.assertEqual(self.visible_scopes(), {self.rule_one.id, self.rule_two.id})

    def test_query_rechecks_grants_when_evaluated_after_revocation(self):
        queryset = scoped_queryset(
            Scope.objects.all(),
            self.user,
            self.action,
            region_field="region_id",
            category_field="category_id",
        )
        RoleGrant.objects.filter(user=self.user, scope=self.rule_one).update(
            revoked_at=timezone.now()
        )
        self.assertEqual(list(queryset.values_list("id", flat=True)), [self.rule_two.id])

    def test_restriction_precedes_grant_and_matches_only_complete_scope(self):
        Restriction.objects.create(
            user=self.user, kind="SERVICE_AREA", scope=self.rule_one, issued_by=self.user
        )
        self.assertEqual(self.visible_scopes(), {self.rule_two.id})
        self.assertFalse(
            has_permission(
                self.user, self.action, region_id=self.region_one, category_id=self.category_one
            )
        )
        self.assertEqual(
            restricted_actions(
                self.user,
                ("orders.create", self.action),
                region_id=self.region_one,
                category_id=self.category_one,
            ),
            {"orders.create", self.action},
        )
        matching = Scope.objects.filter(
            restricted_user_exists(
                self.action,
                user_id=self.user.id,
                region_id=OuterRef("region_id"),
                category_id=OuterRef("category_id"),
            )
        )
        self.assertEqual(list(matching), [self.rule_one])
        self.assertFalse(is_restricted(self.user, "auth.login"))

    def test_global_account_restriction_and_expiry_apply(self):
        restriction = Restriction.objects.create(
            user=self.user,
            kind="ACCOUNT",
            issued_by=self.user,
            starts_at=timezone.now() - timedelta(days=2),
            expires_at=timezone.now() - timedelta(days=1),
        )
        self.assertEqual(self.visible_scopes(), {self.rule_one.id, self.rule_two.id})
        restriction.expires_at = timezone.now() + timedelta(days=1)
        restriction.save(update_fields=["expires_at"])
        self.assertTrue(is_restricted(self.user, "auth.login"))
        self.assertFalse(self.visible_scopes())
