from core.permissions import HasAnyRole
from core.roles import FLEET_MANAGER


class CanReadInventory(HasAnyRole):
    allowed_roles = (FLEET_MANAGER,)
