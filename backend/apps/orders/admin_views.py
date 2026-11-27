"""Admin order inspection and status transition endpoints."""

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_date
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.catalog.models import ProductVariant
from apps.common.permissions import IsAdminRole
from apps.common.services import record_audit_log

from .models import (
    Order,
    OrderStatus,
    OrderStatusHistory,
    PaymentStatus,
    PaymentTransaction,
    TransactionStatus,
)
from .serializers import OrderDetailSerializer, OrderListSerializer

ALLOWED_ADMIN_TRANSITIONS: dict[str, set[str]] = {
    OrderStatus.PENDING_PAYMENT: {OrderStatus.CANCELLED},
    OrderStatus.PAID: {
        OrderStatus.PROCESSING,
        OrderStatus.SHIPPED,
        OrderStatus.CANCELLED,
        OrderStatus.REFUNDED,
    },
    OrderStatus.PROCESSING: {
        OrderStatus.SHIPPED,
        OrderStatus.CANCELLED,
        OrderStatus.REFUNDED,
    },
    OrderStatus.SHIPPED: {OrderStatus.DELIVERED},
    OrderStatus.DELIVERED: {OrderStatus.REFUNDED},
    OrderStatus.CANCELLED: set(),
    OrderStatus.REFUNDED: set(),
}


class AdminOrderListSerializer(OrderListSerializer):
    customer_email = serializers.EmailField(source="user.email", read_only=True)
    customer_name = serializers.CharField(source="user.full_name", read_only=True)

    class Meta(OrderListSerializer.Meta):
        fields = OrderListSerializer.Meta.fields + ["customer_email", "customer_name"]


class AdminOrderDetailSerializer(OrderDetailSerializer):
    customer_email = serializers.EmailField(source="user.email", read_only=True)
    customer_name = serializers.CharField(source="user.full_name", read_only=True)
    allowed_transitions = serializers.SerializerMethodField()

    class Meta(OrderDetailSerializer.Meta):
        fields = OrderDetailSerializer.Meta.fields + [
            "customer_email",
            "customer_name",
            "allowed_transitions",
        ]

    def get_allowed_transitions(self, obj: Order) -> list[str]:
        return sorted(ALLOWED_ADMIN_TRANSITIONS.get(obj.status, set()))


class AdminOrderStatusUpdateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=OrderStatus.choices)
    note = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


@transaction.atomic
def transition_order_status_by_admin(
    *, order: Order, actor, next_status: str, note: str = ""
) -> Order:
    """Validate and execute an admin-initiated order status transition."""
    locked = Order.objects.select_for_update().get(id=order.id)
    if next_status == locked.status:
        return locked

    allowed = ALLOWED_ADMIN_TRANSITIONS.get(locked.status, set())
    if next_status not in allowed:
        raise ValidationError(
            {
                "status": (
                    f"Cannot transition order from {locked.status} to {next_status}. "
                    f"Allowed: {sorted(allowed) or 'none'}."
                )
            }
        )

    prev_status = locked.status
    if next_status in {OrderStatus.CANCELLED, OrderStatus.REFUNDED} and prev_status not in {
        OrderStatus.CANCELLED,
        OrderStatus.REFUNDED,
    }:
        items = list(locked.items.filter(variant__isnull=False).order_by("variant_id"))
        variant_ids = sorted({item.variant_id for item in items if item.variant_id})
        locked_variants = {
            v.id: v
            for v in ProductVariant.objects.select_for_update()
            .filter(id__in=variant_ids)
            .order_by("id")
        }
        for item in items:
            variant = locked_variants.get(item.variant_id)
            if variant is not None:
                variant.stock_qty += item.quantity
                variant.save(update_fields=["stock_qty", "updated_at"])

        if locked.payment_status == PaymentStatus.PAID or next_status == OrderStatus.REFUNDED:
            locked.payment_status = PaymentStatus.REFUNDED

        PaymentTransaction.objects.filter(
            order=locked,
            status__in=[TransactionStatus.INITIATED, TransactionStatus.REQUIRES_ACTION],
        ).update(status=TransactionStatus.CANCELLED)

    locked.status = next_status
    locked.save(update_fields=["status", "payment_status", "updated_at"])

    OrderStatusHistory.objects.create(
        order=locked,
        from_status=prev_status,
        to_status=next_status,
        changed_by=actor,
        note=note.strip() or f"Status updated from {prev_status} to {next_status} by admin.",
    )
    record_audit_log(
        actor=actor,
        action="ORDER_STATUS_UPDATED",
        target_type="Order",
        target_id=locked.order_number,
        summary=f"Order {locked.order_number}: {prev_status} -> {next_status}",
        metadata={"from_status": prev_status, "to_status": next_status, "note": note.strip()},
    )
    return locked


class AdminOrderViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Admin endpoints for inspecting orders and advancing fulfillment status."""

    permission_classes = [IsAdminRole]
    lookup_field = "order_number"

    def get_serializer_class(self):
        return AdminOrderDetailSerializer if self.action == "retrieve" else AdminOrderListSerializer

    def get_queryset(self):
        qs = (
            Order.objects.select_related("user")
            .prefetch_related("items", "transactions", "status_history")
            .order_by("-created_at")
        )

        status_filter = (self.request.query_params.get("status") or "").strip().upper()
        if status_filter:
            qs = qs.filter(status=status_filter)

        payment_filter = (self.request.query_params.get("payment_status") or "").strip().upper()
        if payment_filter:
            qs = qs.filter(payment_status=payment_filter)

        search = (self.request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(order_number__icontains=search)
                | Q(user__email__icontains=search)
                | Q(user__first_name__icontains=search)
                | Q(user__last_name__icontains=search)
            )

        start_raw = self.request.query_params.get("start_date")
        end_raw = self.request.query_params.get("end_date")
        if start_raw:
            parsed_start = parse_date(start_raw)
            if parsed_start:
                qs = qs.filter(created_at__date__gte=parsed_start)
        if end_raw:
            parsed_end = parse_date(end_raw)
            if parsed_end:
                qs = qs.filter(created_at__date__lte=parsed_end)

        return qs

    @extend_schema(
        request=AdminOrderStatusUpdateSerializer,
        responses={200: AdminOrderDetailSerializer},
        tags=["Admin Orders"],
    )
    @action(detail=True, methods=["patch"], url_path="status")
    def update_status(self, request, order_number=None) -> Response:
        order = get_object_or_404(Order, order_number=order_number)
        serializer = AdminOrderStatusUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        updated = transition_order_status_by_admin(
            order=order,
            actor=request.user,
            next_status=serializer.validated_data["status"],
            note=serializer.validated_data.get("note", ""),
        )
        fresh = (
            Order.objects.select_related("user")
            .prefetch_related("items", "transactions", "status_history")
            .get(id=updated.id)
        )
        return Response(AdminOrderDetailSerializer(fresh).data, status=status.HTTP_200_OK)
