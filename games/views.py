import hashlib
import logging
from decimal import Decimal, InvalidOperation
from typing import Optional

from django.core.cache import cache
from django.db.models import Prefetch
from django.http import JsonResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import filters, permissions, serializers, status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Game, Platform
from .serializers import GameSerializer

logger = logging.getLogger(__name__)
CACHE_TTL = 60


class GameRolePermission(permissions.DjangoModelPermissions):
    """
    - Неавторизованные пользователи: только безопасные методы чтения (GET, HEAD, OPTIONS).
    - Читатели (group with view_game): просмотр (GET).
    - Редакторы (groups with add_game, change_game): создание (POST) и изменение (PUT/PATCH),
      при наличии view_game — просмотр; без delete_game удаление (DELETE) запрещено.
    """

    perms_map = {
        "GET": ["%(app_label)s.view_%(model_name)s"],
        "OPTIONS": [],
        "HEAD": [],
        "POST": ["%(app_label)s.add_%(model_name)s"],
        "PUT": ["%(app_label)s.change_%(model_name)s"],
        "PATCH": ["%(app_label)s.change_%(model_name)s"],
        "DELETE": ["%(app_label)s.delete_%(model_name)s"],
    }

    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS and (
            not request.user or not request.user.is_authenticated
        ):
            return True

        return super().has_permission(request, view)


def cached_response(request, get_response):
    cache_key = "games-api:" + hashlib.md5(
        request.get_full_path().encode("utf-8")
    ).hexdigest()
    cached_data = cache.get(cache_key)
    if cached_data is not None:
        return Response(cached_data)

    response = get_response()
    if response.status_code == status.HTTP_200_OK:
        cache.set(cache_key, response.data, CACHE_TTL)
    return response


def invalidate_games_cache():
    cache.clear()


def games_plain_django(request):
    data = list(Game.objects.values("id", "title", "genre", "rating", "released"))
    return JsonResponse(data, safe=False)


def _parse_rating_param(raw_value: Optional[str], param_name: str) -> Optional[Decimal]:
    if raw_value is None or raw_value.strip() == "":
        return None

    try:
        value = Decimal(raw_value.strip())
    except InvalidOperation:
        raise ValidationError({param_name: "Рейтинг должен быть числом от 0 до 10."})

    if not value.is_finite():
        raise ValidationError({param_name: "Рейтинг должен быть конечным числом от 0 до 10."})

    if not (Decimal("0") <= value <= Decimal("10")):
        raise ValidationError({param_name: "Рейтинг должен быть в диапазоне от 0 до 10."})

    return value


class HelloAPIView(APIView):
    @extend_schema(
        responses=inline_serializer(
            name="HelloResponse",
            fields={
                "message": serializers.CharField(),
                "status": serializers.CharField(),
            },
        ),
        tags=["Общее"],
    )
    def get(self, request):
        return Response({"message": "Hello, DRF!", "status": "It works on my machine"})


class GameViewSet(viewsets.ModelViewSet):
    serializer_class = GameSerializer
    permission_classes = [GameRolePermission]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["title", "genre", "developer__name"]
    ordering_fields = ["title", "rating", "released", "created_at"]
    ordering = ["-created_at", "-id"]

    def get_queryset(self):
        queryset = Game.objects.select_related("developer").prefetch_related(
            Prefetch("platforms", queryset=Platform.objects.order_by("name"))
        )
        genre = self.request.query_params.get("genre")
        developer_id = self.request.query_params.get("developer")
        platform_id = self.request.query_params.get("platform")
        if genre:
            queryset = queryset.filter(genre=genre)
        if developer_id:
            queryset = queryset.filter(developer_id=developer_id)
        if platform_id:
            queryset = queryset.filter(platforms__id=platform_id)

        min_rating = self.request.query_params.get("min_rating")
        max_rating = self.request.query_params.get("max_rating")
        if min_rating is not None or max_rating is not None:
            min_value = _parse_rating_param(min_rating, "min_rating")
            max_value = _parse_rating_param(max_rating, "max_rating")

            if min_value is not None and max_value is not None and min_value > max_value:
                raise ValidationError({"rating": "min_rating не может быть больше max_rating."})

            if min_value is not None:
                queryset = queryset.filter(rating__gte=min_value)
            if max_value is not None:
                queryset = queryset.filter(rating__lte=max_value)

        return queryset.distinct()

    @extend_schema(
        parameters=[
            OpenApiParameter("search", OpenApiTypes.STR, description="Поиск по названию, жанру или разработчику."),
            OpenApiParameter("genre", OpenApiTypes.STR, description="Фильтр по жанру."),
            OpenApiParameter("developer", OpenApiTypes.INT, description="ID разработчика."),
            OpenApiParameter("platform", OpenApiTypes.INT, description="ID платформы."),
            OpenApiParameter("min_rating", OpenApiTypes.NUMBER, description="Минимальный рейтинг (0–10)."),
            OpenApiParameter("max_rating", OpenApiTypes.NUMBER, description="Максимальный рейтинг (0–10)."),
        ],
        tags=["Игры"],
    )
    def list(self, request, *args, **kwargs):
        return cached_response(
            request, lambda: super(GameViewSet, self).list(request, *args, **kwargs)
        )

    def retrieve(self, request, *args, **kwargs):
        return cached_response(
            request, lambda: super(GameViewSet, self).retrieve(request, *args, **kwargs)
        )

    def perform_create(self, serializer):
        serializer.save()
        logger.info("Создана игра")
        invalidate_games_cache()

    def perform_update(self, serializer):
        serializer.save()
        invalidate_games_cache()

    def perform_destroy(self, instance):
        instance.delete()
        invalidate_games_cache()


class DeveloperGameViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Game.objects.all()
    serializer_class = GameSerializer

    def get_queryset(self):
        queryset = Game.objects.select_related("developer").prefetch_related(
            Prefetch("platforms", queryset=Platform.objects.order_by("name"))
        )
        developer_id = self.kwargs.get("developer_pk")
        if developer_id is not None:
            queryset = queryset.filter(developer_id=developer_id)
        return queryset

    def list(self, request, *args, **kwargs):
        return cached_response(
            request,
            lambda: super(DeveloperGameViewSet, self).list(request, *args, **kwargs),
        )