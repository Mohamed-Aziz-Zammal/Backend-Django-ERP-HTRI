from rest_framework import viewsets

from .models import Customer
from .permissions import CanReadCustomers
from .serializers import CustomerSerializer


class CustomerViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = CustomerSerializer
    permission_classes = [CanReadCustomers]
    queryset = Customer.objects.order_by("name", "id")
