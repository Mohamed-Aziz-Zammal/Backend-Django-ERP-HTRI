from rest_framework.permissions import BasePermission


class HasAnyRole(BasePermission):
    """
    Allow superusers, and users who belong to one of allowed_roles.
    Subclass it and set allowed_roles. An empty tuple means superuser only.
    """

    allowed_roles = ()

    def has_permission(self, request, view):
        user = request.user

        if not user or not user.is_authenticated:
            return False

        if user.is_superuser:
            return True

        return user.groups.filter(name__in=self.allowed_roles).exists()