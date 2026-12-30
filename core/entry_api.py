from collections.abc import Mapping

from rest_framework import serializers, status, viewsets
from rest_framework.response import Response
from rest_framework.utils.html import is_html_input

from .entry_services import entry_transaction, save_entry
from .permissions import HasAnyRole
from .roles import DATA_ENTRY


class CanWriteEntry(HasAnyRole):
    allowed_roles = (DATA_ENTRY,)


class CanDeleteEntry(HasAnyRole):
    allowed_roles = ()


class EntryInput(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping):
            errors = {}
            for key, value in data.items():
                field = self.fields.get(key)
                if field is None:
                    errors[key] = ["Ce champ n'est pas autorisé."]
                elif isinstance(field, serializers.CharField) and not isinstance(value, str):
                    if value is not None or not field.allow_null:
                        errors[key] = ["Une chaîne de caractères est requise."]
                elif isinstance(field, serializers.PrimaryKeyRelatedField):
                    if is_html_input(data) and isinstance(value, str) and value.isdecimal() and len(value) <= 19:
                        value = int(value)
                    if type(value) is not int or not 0 < value < 2**63:
                        errors[key] = ["Un identifiant entier positif est requis."]
            if errors:
                raise serializers.ValidationError(errors)
        return super().to_internal_value(data)


class EntryViewSet(viewsets.ModelViewSet):
    http_method_names = ["get", "post", "put", "delete", "head", "options"]
    input_class = None

    def get_permissions(self):
        if self.action == "destroy":
            return [CanDeleteEntry()]
        if self.action in ("create", "update", "complete"):
            return [CanWriteEntry()]
        return super().get_permissions()

    def get_serializer_class(self):
        if self.action in ("create", "update"):
            return self.input_class
        return super().get_serializer_class()

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action in ("update", "destroy", "corrections"):
            return queryset.select_for_update(of=("self",))
        return queryset

    def persist(self, instance, values):
        return save_entry(instance, values)

    def _write(self, request, creating):
        with entry_transaction():
            instance = self.queryset.model() if creating else self.get_object()
            payload = self.get_serializer(instance=None if creating else instance, data=request.data)
            payload.is_valid(raise_exception=True)
            saved = self.persist(instance, payload.validated_data)
            data = self.serializer_class(saved, context=self.get_serializer_context()).data
        return Response(data, status=status.HTTP_201_CREATED if creating else status.HTTP_200_OK)

    def create(self, request, *args, **kwargs):
        return self._write(request, creating=True)

    def update(self, request, *args, **kwargs):
        return self._write(request, creating=False)

    def destroy(self, request, *args, **kwargs):
        with entry_transaction():
            self.perform_destroy(self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)

