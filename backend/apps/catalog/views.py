"""Public and admin API views for catalog."""

from django.db import transaction
from django.db.models import Avg, Count, ProtectedError, Q, Sum
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticatedOrReadOnly
from rest_framework.response import Response

from apps.common.permissions import IsAdminRole

from .filters import ProductFilter
from .models import Category, Product, ProductImage, Review
from .serializers import (
    AdminCategorySerializer,
    AdminProductImageUploadSerializer,
    AdminProductSerializer,
    CategorySerializer,
    ProductDetailSerializer,
    ProductListSerializer,
    ReviewSerializer,
)


class ConflictError(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Operation conflicts with existing dependent records."
    default_code = "CONFLICT"


def _annotated_products_queryset(*, active_only: bool = True):
    qs = Product.objects.select_related("category", "category__parent").prefetch_related(
        "images", "variants"
    )
    if active_only:
        qs = qs.filter(is_active=True, category__is_active=True)

    return qs.annotate(
        total_stock=Coalesce(Sum("variants__stock_qty", filter=Q(variants__is_active=True)), 0),
        average_rating=Avg("reviews__rating"),
        review_count=Count("reviews", distinct=True),
    )


class CategoryListView(generics.ListAPIView):
    """List top-level active categories with their active subcategories."""

    serializer_class = CategorySerializer
    permission_classes = [AllowAny]
    pagination_class = None

    def get_queryset(self):
        return (
            Category.objects.filter(is_active=True, parent__isnull=True)
            .prefetch_related("children")
            .order_by("sort_order", "name")
        )


class ProductListView(generics.ListAPIView):
    """Search, filter, sort, and paginate active catalog products."""

    serializer_class = ProductListSerializer
    permission_classes = [AllowAny]
    filterset_class = ProductFilter
    ordering_fields = ["base_price", "created_at", "name", "average_rating"]
    ordering = ["-created_at"]

    def get_queryset(self):
        return _annotated_products_queryset(active_only=True)


class ProductDetailView(generics.RetrieveAPIView):
    """Retrieve full details for a single active product by slug."""

    serializer_class = ProductDetailSerializer
    permission_classes = [AllowAny]
    lookup_field = "slug"

    def get_queryset(self):
        return _annotated_products_queryset(active_only=True)


class ProductRecommendationsView(generics.ListAPIView):
    """Return up to 4 related products from the same category tree."""

    serializer_class = ProductListSerializer
    permission_classes = [AllowAny]
    pagination_class = None

    def get_queryset(self):
        product = get_object_or_404(Product, slug=self.kwargs["slug"], is_active=True)
        root_category_id = product.category.parent_id or product.category_id
        return (
            _annotated_products_queryset(active_only=True)
            .filter(Q(category_id=root_category_id) | Q(category__parent_id=root_category_id))
            .exclude(id=product.id)
            .order_by("-is_featured", "-created_at")[:4]
        )


class ProductReviewListCreateView(generics.ListCreateAPIView):
    """List reviews for a product or post a verified review when authenticated."""

    serializer_class = ReviewSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]

    def _get_product(self) -> Product:
        return get_object_or_404(Product, slug=self.kwargs["slug"], is_active=True)

    def get_queryset(self):
        product = self._get_product()
        return Review.objects.filter(product=product).select_related("user")

    def get_serializer_context(self) -> dict:
        context = super().get_serializer_context()
        if getattr(self, "swagger_fake_view", False):
            return context
        context["product"] = self._get_product()
        return context


class AdminCategoryViewSet(viewsets.ModelViewSet):
    """Admin category management endpoints."""

    queryset = Category.objects.select_related("parent").all().order_by("sort_order", "name")
    serializer_class = AdminCategorySerializer
    permission_classes = [IsAdminRole]
    pagination_class = None

    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError as exc:
            raise ConflictError("Cannot delete a category that still contains products.") from exc


class AdminProductViewSet(viewsets.ModelViewSet):
    """Admin product, variant, and image management endpoints."""

    serializer_class = AdminProductSerializer
    permission_classes = [IsAdminRole]

    def get_queryset(self):
        return (
            Product.objects.select_related("category").prefetch_related("variants", "images").all()
        )

    @extend_schema(
        request=AdminProductImageUploadSerializer,
        responses={201: AdminProductImageUploadSerializer},
        tags=["Admin Catalog"],
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="images",
        parser_classes=[MultiPartParser, FormParser],
    )
    def upload_image(self, request, pk=None) -> Response:
        product = self.get_object()
        serializer = AdminProductImageUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            if serializer.validated_data.get("is_primary"):
                ProductImage.objects.filter(product=product, is_primary=True).update(
                    is_primary=False
                )
            image = serializer.save(product=product)

        return Response(
            AdminProductImageUploadSerializer(image, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )

    @action(
        detail=True,
        methods=["delete"],
        url_path=r"images/(?P<image_id>[^/.]+)",
    )
    def delete_image(self, request, pk=None, image_id=None) -> Response:
        product = self.get_object()
        image = get_object_or_404(ProductImage, id=image_id, product=product)
        image.image.delete(save=False)
        image.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
