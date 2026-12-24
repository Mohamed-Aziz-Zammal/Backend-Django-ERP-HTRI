from core.permissions import HasAnyRole
from core.roles import DISPATCHER, FLEET_MANAGER


class CanReadFleetResources(HasAnyRole):
    allowed_roles = (DISPATCHER, FLEET_MANAGER)
