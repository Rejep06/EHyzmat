from django.apps import AppConfig


class AccessControlConfig(AppConfig):
    name = "hyzmat.access_control"

    def ready(self):
        from . import schema  # noqa: F401
