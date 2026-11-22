from collections.abc import Mapping

from rest_framework import serializers

from .models import MAX_MONEY, PaymentEventKind, PaymentEventOutcome, PaymentIntentStatus


class PaymentInput(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and data.keys() - self.fields.keys():
            raise serializers.ValidationError(
                {"non_field_errors": ["Запрос содержит неизвестные поля."]}
            )
        return super().to_internal_value(data)


class PaymentIntentCreate(PaymentInput):
    plan_version_id = serializers.UUIDField()


class PaymentIntentItem(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    plan_version_id = serializers.UUIDField(read_only=True)
    amount_minor = serializers.IntegerField(read_only=True, min_value=1)
    currency = serializers.CharField(read_only=True)
    status = serializers.ChoiceField(choices=PaymentIntentStatus.choices, read_only=True)
    version = serializers.IntegerField(read_only=True, min_value=1)
    is_test = serializers.BooleanField(read_only=True)
    expires_at = serializers.DateTimeField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class PaymentIntentPage(serializers.Serializer):
    results = PaymentIntentItem(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class PaymentTestEvent(PaymentInput):
    intent_id = serializers.UUIDField()
    external_event_id = serializers.RegexField(r"^[A-Za-z0-9_.:-]{1,128}$", trim_whitespace=False)
    external_transaction_id = serializers.RegexField(
        r"^[A-Za-z0-9_.:-]{1,128}$", trim_whitespace=False
    )
    external_refund_id = serializers.RegexField(
        r"^[A-Za-z0-9_.:-]{1,128}$",
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=False,
    )
    kind = serializers.ChoiceField(choices=PaymentEventKind.choices)
    amount_minor = serializers.IntegerField(min_value=1, max_value=MAX_MONEY)
    currency = serializers.RegexField(r"^[A-Z]{3}$", trim_whitespace=False)
    payee = serializers.CharField(min_length=1, max_length=128, trim_whitespace=False)
    fee_minor = serializers.IntegerField(min_value=0, max_value=MAX_MONEY, default=0)
    insurance_transit_minor = serializers.IntegerField(min_value=0, max_value=MAX_MONEY, default=0)
    occurred_at = serializers.DateTimeField()

    def to_internal_value(self, data):
        if isinstance(data, Mapping):
            money_fields = ("amount_minor", "fee_minor", "insurance_transit_minor")
            if any(field in data and type(data[field]) is not int for field in money_fields):
                raise serializers.ValidationError(
                    {"non_field_errors": ["Денежные суммы указываются целыми числами."]}
                )
            string_fields = (
                "external_event_id",
                "external_transaction_id",
                "external_refund_id",
                "payee",
                "currency",
            )
            if any(
                field in data
                and (not isinstance(data[field], str) or data[field].strip() != data[field])
                for field in string_fields
            ):
                raise serializers.ValidationError(
                    {"non_field_errors": ["Некорректный платёжный идентификатор."]}
                )
        return super().to_internal_value(data)

    def validate(self, attrs):
        if attrs["kind"] == PaymentEventKind.REFUNDED:
            if (
                not attrs["external_refund_id"]
                or attrs["fee_minor"]
                or attrs["insurance_transit_minor"]
            ):
                raise serializers.ValidationError("Недействительные поля возврата.")
        elif attrs["external_refund_id"]:
            raise serializers.ValidationError(
                "Идентификатор возврата допустим только для возврата."
            )
        return attrs


class PaymentWebhookReceipt(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    outcome = serializers.ChoiceField(choices=PaymentEventOutcome.choices, read_only=True)


class PaymentReconciliationItem(PaymentWebhookReceipt):
    intent_id = serializers.UUIDField(read_only=True)
    kind = serializers.ChoiceField(choices=PaymentEventKind.choices, read_only=True)
    provider = serializers.CharField(read_only=True)
    external_event_id = serializers.CharField(read_only=True)
    external_transaction_id = serializers.CharField(read_only=True)
    external_refund_id = serializers.CharField(read_only=True, allow_blank=True)
    amount_minor = serializers.IntegerField(read_only=True, min_value=1)
    currency = serializers.CharField(read_only=True)
    result_code = serializers.CharField(read_only=True, allow_blank=True)
    occurred_at = serializers.DateTimeField(read_only=True)
    received_at = serializers.DateTimeField(read_only=True)


class PaymentReconciliationPage(serializers.Serializer):
    results = PaymentReconciliationItem(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class PaymentReceiptItem(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    intent_id = serializers.UUIDField(read_only=True)
    amount_minor = serializers.IntegerField(read_only=True, min_value=1)
    currency = serializers.CharField(read_only=True)
    refunded_minor = serializers.IntegerField(read_only=True, min_value=0)
    is_test = serializers.BooleanField(read_only=True)
    confirmed_at = serializers.DateTimeField(read_only=True)


class PaymentLedgerItem(PaymentReceiptItem):
    fee_minor = serializers.IntegerField(read_only=True, min_value=0)
    insurance_transit_minor = serializers.IntegerField(read_only=True, min_value=0)


class PaymentLedgerPage(serializers.Serializer):
    results = PaymentLedgerItem(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class PaymentRefundItem(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    amount_minor = serializers.IntegerField(read_only=True, min_value=1)
    currency = serializers.CharField(read_only=True)
    confirmed_at = serializers.DateTimeField(read_only=True)
    is_test = serializers.BooleanField(read_only=True)


class PaymentRefundPage(serializers.Serializer):
    results = PaymentRefundItem(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)
