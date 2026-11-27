"""Health and readiness check endpoints."""

from django.db import connections
from django.db.migrations.executor import MigrationExecutor
from django.db.utils import OperationalError
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView


class HealthCheckView(APIView):
    """Verify application and database liveness."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(responses={200: dict, 503: dict}, tags=["System"])
    def get(self, request) -> Response:
        db_ok = True
        try:
            with connections["default"].cursor() as cursor:
                cursor.execute("SELECT 1")
        except OperationalError:
            db_ok = False

        payload = {"status": "ok" if db_ok else "degraded", "database": db_ok}
        http_status = status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE
        return Response(payload, status=http_status)


class ReadinessCheckView(APIView):
    """Verify database connectivity and zero pending migrations."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(responses={200: dict, 503: dict}, tags=["System"])
    def get(self, request) -> Response:
        db_ok = True
        migrations_ok = False
        try:
            connection = connections["default"]
            connection.ensure_connection()
            executor = MigrationExecutor(connection)
            plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
            migrations_ok = len(plan) == 0
        except OperationalError:
            db_ok = False

        ready = db_ok and migrations_ok
        payload = {
            "status": "ready" if ready else "not_ready",
            "database": db_ok,
            "migrations_applied": migrations_ok,
        }
        return Response(
            payload,
            status=status.HTTP_200_OK if ready else status.HTTP_503_SERVICE_UNAVAILABLE,
        )
