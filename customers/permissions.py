from core.permissions import HasAnyRole
from core.roles import DATA_ENTRY


class CanReadCustomers(HasAnyRole):
    allowed_roles = (DATA_ENTRY,)
