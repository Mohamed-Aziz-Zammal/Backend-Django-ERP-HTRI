from core.permissions import HasAnyRole
from core.roles import COORDINATOR, DISPATCHER, PLANNER


class CanCoordinateExports(HasAnyRole):
    allowed_roles = (COORDINATOR,)


class CanReadOperations(HasAnyRole):
    allowed_roles = (PLANNER, DISPATCHER)


class CanCreateOperations(HasAnyRole):
    allowed_roles = (PLANNER,)


class CanReceiveLoads(HasAnyRole):
    allowed_roles = (DISPATCHER,)


class CanManagePark(HasAnyRole):
    allowed_roles = (PLANNER, DISPATCHER)
