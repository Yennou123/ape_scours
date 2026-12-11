"""URLconf used only by permission tests."""

from __future__ import annotations

from django.urls import path
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsDoctor


class DoctorOnlyView(APIView):
    """Test view protected by the doctor permission."""

    permission_classes = [IsDoctor]

    def get(self, request):
        """Return a minimal payload when the permission allows it."""
        return Response({"status": "ok"})


urlpatterns = [
    path("doctor-only/", DoctorOnlyView.as_view(), name="doctor-only"),
]
