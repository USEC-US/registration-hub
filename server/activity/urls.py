from django.urls import path

from .views import source_ports

urlpatterns = [
    path("activity/source-ports/", source_ports, name="activity-source-ports"),
]
