
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError

from .models import (
    Dossier,
    Booking,
    Container,
    ContainerMovement,
    BookingContainer,
)
from .services import (
    change_container_status, lock_booking, save_assignment, save_booking, save_container, save_dossier,
)


class EntryAdmin(admin.ModelAdmin):
    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_delete_permission(request, obj)

    def save_model(self, request, obj, form, change):
        # Admin already wraps the form in an atomic transaction. Reload the
        # original relationships before applying the same guards as the API.
        model = type(obj)
        fields, persist = {
            Dossier: (("customer", "dossier_reference"), save_dossier),
            Booking: (("dossier", "booking_reference"), save_booking),
            Container: (("container_number", "container_type"), save_container),
            BookingContainer: (("booking", "container", "seal_number"), save_assignment),
        }[model]
        try:
            if not change:
                if model is BookingContainer:
                    lock_booking(obj.booking_id)
                return super().save_model(request, obj, form, change)
            if model is BookingContainer:
                lock_booking(obj.booking_id)
            original = model.objects.select_for_update(no_key=True).get(pk=obj.pk)
            persist(original, {key: getattr(obj, key) for key in fields})
        except (ValidationError, model.DoesNotExist) as exc:
            raise PermissionDenied("Modification impossible.") from exc


@admin.register(Dossier)
class DossierAdmin(EntryAdmin):
    list_display = (
        "dossier_reference",
        "customer",
        "created_at",
    )
    search_fields = (
        "dossier_reference",
        "customer__name",
    )


@admin.register(Booking)
class BookingAdmin(EntryAdmin):
    list_display = (
        "booking_reference",
        "dossier",
        "created_at",
    )
    search_fields = (
        "booking_reference",
        "dossier__dossier_reference",
    )


class ContainerMovementInline(admin.TabularInline):
    model = ContainerMovement
    extra = 0
    can_delete = False
    fields = (
        "previous_status",
        "new_status",
        "moved_at",
        "created_by",
        "notes",
    )
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Container)
class ContainerAdmin(EntryAdmin):
    list_display = (
        "container_number",
        "container_type",
        "status",
        "status_updated_at",
        "created_at",
    )
    list_filter = ("status", "container_type")
    search_fields = ("container_number",)
    readonly_fields = (
        "status",
        "status_updated_at",
        "created_at",
    )
    inlines = (ContainerMovementInline,)

    actions = (
        "advance_status",
        "revert_status",
    )

    @admin.action(permissions=["change"], description="Avancer au statut suivant")
    def advance_status(self, request, queryset):
        self._change_selected_containers(
            request,
            queryset,
            direction=1,
        )

    @admin.action(permissions=["change"], description="Revenir au statut précédent")
    def revert_status(self, request, queryset):
        self._change_selected_containers(
            request,
            queryset,
            direction=-1,
        )

    def _change_selected_containers(
        self,
        request,
        queryset,
        direction,
    ):
        status_order = [
            Container.Status.EMPTY_IN_STORAGE,
            Container.Status.OUT_FOR_LOADING,
            Container.Status.LOADED,
            Container.Status.SHIPPED,
        ]

        success_count = 0
        error_count = 0

        for container in queryset:
            try:
                current_index = status_order.index(
                    container.status
                )
                new_index = current_index + direction

                if not 0 <= new_index < len(status_order):
                    raise ValidationError(
                        "Aucun statut supplémentaire disponible "
                        "dans cette direction."
                    )

                new_status = status_order[new_index]

                change_container_status(
                    container_id=container.pk,
                    new_status=new_status,
                    user=request.user,
                    notes="Modification effectuée depuis Django Admin.",
                )

                success_count += 1

            except (ValidationError, ValueError) as exc:
                error_count += 1
                self.message_user(
                    request,
                    f"{container.container_number} : {exc}",
                    level=messages.ERROR,
                )

        if success_count:
            self.message_user(
                request,
                f"{success_count} conteneur(s) modifié(s) avec succès.",
                level=messages.SUCCESS,
            )

        if error_count:
            self.message_user(
                request,
                f"{error_count} conteneur(s) non modifié(s).",
                level=messages.WARNING,
            )


@admin.register(ContainerMovement)
class ContainerMovementAdmin(admin.ModelAdmin):
    list_display = (
        "container",
        "previous_status",
        "new_status",
        "moved_at",
        "created_by",
    )
    list_filter = (
        "previous_status",
        "new_status",
        "moved_at",
    )
    search_fields = (
        "container__container_number",
        "created_by__username",
    )
    readonly_fields = (
        "container",
        "previous_status",
        "new_status",
        "moved_at",
        "created_by",
        "notes",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(BookingContainer)
class BookingContainerAdmin(EntryAdmin):
    actions = None

    def delete_model(self, request, obj):
        try:
            lock_booking(obj.booking_id)
        except ValidationError as exc:
            raise PermissionDenied("Suppression impossible.") from exc
        super().delete_model(request, obj)

    list_display = (
        "booking",
        "container",
        "seal_number",
        "assigned_at",
    )
    search_fields = (
        "booking__booking_reference",
        "container__container_number",
    )
