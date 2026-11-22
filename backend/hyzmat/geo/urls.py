from django.urls import path

from . import api, views

urlpatterns = [
    path("geo/openapi", api.GeoContractView.as_view()),
    path("geo/config", api.MapConfigView.as_view()),
    path("geo/routes", api.RouteView.as_view()),
    path("geo/search", api.SearchView.as_view()),
    path("geo/reverse", api.ReverseView.as_view()),
    path("geo/coverage", api.CoverageView.as_view()),
    path("admin/geo/config", api.AdminMapConfigView.as_view()),
    path("admin/geo/routes", api.AdminRouteView.as_view()),
    path("admin/geo/search", api.AdminSearchView.as_view()),
    path("admin/geo/reverse", api.AdminReverseView.as_view()),
    path("regions", views.RegionListView.as_view()),
    path("cities", views.CityListView.as_view()),
    path("service-areas", views.ServiceAreaListView.as_view()),
    path("admin/regions", views.AdminRegionListView.as_view()),
    path("admin/regions/<uuid:pk>", views.AdminRegionDetailView.as_view()),
    path("admin/cities", views.AdminCityListView.as_view()),
    path("admin/cities/<uuid:pk>", views.AdminCityDetailView.as_view()),
    path("admin/service-areas", views.AdminServiceAreaListView.as_view()),
    path("admin/service-areas/<uuid:pk>", views.AdminServiceAreaDetailView.as_view()),
]
