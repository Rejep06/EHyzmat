from django.db.models import Q

from .models import City, Region, RegionKind


def launched_regions():
    return Region.objects.filter(is_launched=True).filter(
        Q(parent__isnull=True)
        | Q(
            parent__is_launched=True,
            parent__kind__in=[RegionKind.VELAYAT, RegionKind.INDEPENDENT_CITY],
        )
    )


def launched_cities():
    return City.objects.filter(is_launched=True, region__in=launched_regions())
