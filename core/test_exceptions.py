from django.core.exceptions import PermissionDenied, ValidationError as DjangoValidationError
from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError
from rest_framework.settings import api_settings

from core.exceptions import custom_exception_handler


class ExceptionHandlerTests(SimpleTestCase):
    def assert_response(self, exc, status, body):
        response = custom_exception_handler(exc, {})
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.data, body)

    def test_field_errors(self):
        error = DjangoValidationError("Minimum : %(min)s.", params={"min": 1})
        exc = DjangoValidationError({"rotations": [error], "driver": "Chauffeur requis."})
        self.assert_response(exc, 400, {
            "rotations": ["Minimum : 1."],
            "driver": ["Chauffeur requis."],
        })

    def test_single_non_field_error(self):
        exc = DjangoValidationError("BT %(bt)s invalide.", params={"bt": "DEMO-AZIZ-1"})
        self.assert_response(exc, 400, {"non_field_errors": ["BT DEMO-AZIZ-1 invalide."]})

    def test_multiple_non_field_errors(self):
        messages = ["Camion indisponible.", "Chauffeur indisponible."]
        self.assert_response(DjangoValidationError(messages), 400, {"non_field_errors": messages})

    def test_all_errors_with_field_errors(self):
        exc = DjangoValidationError({"__all__": "Conflit.", "vehicle": "Camion requis."})
        self.assert_response(exc, 400, {
            "non_field_errors": ["Conflit."],
            "vehicle": ["Camion requis."],
        })

    def test_drf_validation_error(self):
        self.assert_response(ValidationError("Invalide."), 400, ["Invalide."])

    def test_permission_denied(self):
        self.assert_response(PermissionDenied("Accès refusé."), 403, {"detail": "Accès refusé."})

    def test_unhandled_exception(self):
        self.assertIsNone(custom_exception_handler(ValueError(), {}))

    def test_handler_registration(self):
        self.assertIs(api_settings.EXCEPTION_HANDLER, custom_exception_handler)
