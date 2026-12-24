from core.permissions import HasAnyRole
from core.roles import FLEET_MANAGER


class CanReadMaintenance(HasAnyRole):
    allowed_roles = (FLEET_MANAGER,)
