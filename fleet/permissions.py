from core.permissions import HasAnyRole
from core.roles import DISPATCHER, FLEET_MANAGER


class CanReadFleetResources(HasAnyRole):
    allowed_roles = (DISPATCHER, FLEET_MANAGER)


class CanManageDrivers(HasAnyRole):
    allowed_roles = (DISPATCHER,)


class CanReadFleetMonitoring(HasAnyRole):
    allowed_roles = (FLEET_MANAGER,)
