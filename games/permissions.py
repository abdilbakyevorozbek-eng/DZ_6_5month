from rest_framework.permissions import BasePermission, SAFE_METHODS

READERS_GROUPS = {"Читатели", "Readers"}
EDITORS_GROUPS = {"Редакторы", "Editors"}


def _in_groups(user, group_names: set) -> bool:
    if not user or not user.is_authenticated:
        return False
    return user.groups.filter(name__in=group_names).exists()


class IsAdminOrReadOnly(BasePermission):
    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        return bool(request.user and request.user.is_authenticated and request.user.is_staff)


class GameCatalogPermission(BasePermission):
    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True

        user = request.user
        if not user or not user.is_authenticated:
            return False

        if user.is_staff or user.is_superuser:
            return True

        if request.method == "POST":
            return _in_groups(user, EDITORS_GROUPS)

        if request.method in ("PUT", "PATCH"):
            return _in_groups(user, EDITORS_GROUPS)

        # DELETE и остальные небезопасные методы
        return False