from core.entry_api import EntryViewSet

from .models import Customer
from .permissions import CanReadCustomers
from .serializers import CustomerInput, CustomerSerializer


class CustomerViewSet(EntryViewSet):
    input_class = CustomerInput
    serializer_class = CustomerSerializer
    permission_classes = [CanReadCustomers]
    queryset = Customer.objects.order_by("name", "id")
