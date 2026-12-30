from django.urls import path

from qfieldcloud.delta.views import (
    ApplyView,
    ListCreateDeltasView,
    ListDeltasByDeltafileView,
)

urlpatterns = [
    path("deltas/<uuid:projectid>/", ListCreateDeltasView.as_view()),
    path(
        "deltas/<uuid:projectid>/<uuid:deltafileid>/",
        ListDeltasByDeltafileView.as_view(),
    ),
    path("deltas/apply/<uuid:projectid>/", ApplyView.as_view()),
]
