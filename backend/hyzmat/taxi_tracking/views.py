import re

from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.core.views import ErrorEnvelopeSerializer

from .models import TrackingStatus
from .services import (
    clear_driver_points,
    driver_tracking,
    point_payload,
    record_taxi_point,
    rider_tracking,
)

ERRORS = {400: ErrorEnvelopeSerializer, 401: ErrorEnvelopeSerializer, 404: ErrorEnvelopeSerializer}


class PointTimestampField(serializers.DateTimeField):
    def to_internal_value(self, value):
        if not isinstance(value, str) or not re.search(r"(?:Z|[+-][0-9]{2}:[0-9]{2})$", value):
            self.fail("invalid", format="ISO-8601 with timezone")
        return super().to_internal_value(value)


class TaxiPointInput(serializers.Serializer):
    client_point_id = serializers.UUIDField()
    latitude = serializers.FloatField(min_value=-90, max_value=90)
    longitude = serializers.FloatField(min_value=-180, max_value=180)
    accuracy_m = serializers.FloatField(min_value=0, max_value=500)
    captured_at = PointTimestampField(help_text="Device capture time with explicit timezone.")
    consent = serializers.BooleanField(help_text="Explicit authorization for this location update.")
    service_id = serializers.UUIDField(
        required=False,
        help_text="An own taxi service with an active availability lease. Exclusive with order_id.",
    )
    order_id = serializers.UUIDField(
        required=False,
        help_text="A taxi order currently assigned to the driver. Exclusive with service_id.",
    )


class TaxiPointOutput(serializers.Serializer):
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()
    accuracy_m = serializers.FloatField()
    captured_at = serializers.DateTimeField()
    received_at = serializers.DateTimeField()
    fresh = serializers.BooleanField(help_text="Both timestamps are within the freshness window.")


class DriverTrackingOutput(serializers.Serializer):
    status = serializers.ChoiceField(choices=TrackingStatus.choices)
    connected = serializers.BooleanField(help_text="A fresh update exists for a valid scope.")
    position = TaxiPointOutput(allow_null=True)


class RiderTrackingOutput(DriverTrackingOutput):
    straight_line_to_pickup_m = serializers.IntegerField(
        allow_null=True,
        help_text="Straight-line distance in meters. Not distance along roads.",
    )
    road_eta_seconds = serializers.IntegerField(
        allow_null=True,
        help_text="Null while a routing provider is unavailable.",
    )


class TaxiTrackingMe(APIView):
    @extend_schema(
        operation_id="getMyTaxiTracking",
        tags=["taxi-tracking"],
        responses={200: DriverTrackingOutput, **ERRORS},
    )
    def get(self, request):
        return Response(DriverTrackingOutput(driver_tracking(request.user)).data)

    @extend_schema(
        operation_id="clearMyTaxiTracking",
        tags=["taxi-tracking"],
        summary="Stop sharing by clearing all points owned by the current driver",
        responses={204: None, **ERRORS},
    )
    def delete(self, request):
        clear_driver_points(request.user)
        return Response(status=204)


class TaxiPointCollection(APIView):
    @extend_schema(
        operation_id="recordTaxiLocation",
        tags=["taxi-tracking"],
        request=TaxiPointInput,
        responses={
            200: TaxiPointOutput,
            201: TaxiPointOutput,
            **ERRORS,
            403: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request):
        data = TaxiPointInput(data=request.data)
        data.is_valid(raise_exception=True)
        point, created = record_taxi_point(request.user, **data.validated_data)
        return Response(
            TaxiPointOutput(point_payload(point, timezone.now())).data,
            status=201 if created else 200,
        )


class TaxiOrderTracking(APIView):
    @extend_schema(
        operation_id="getAssignedTaxiTracking",
        tags=["taxi-tracking"],
        summary="Get the latest point shared with the passenger of this active taxi assignment",
        responses={200: RiderTrackingOutput, **ERRORS},
    )
    def get(self, request, order_id):
        return Response(RiderTrackingOutput(rider_tracking(request.user, order_id)).data)
