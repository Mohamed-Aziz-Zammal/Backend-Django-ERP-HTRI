from core.permissions import HasAnyRole
from core.roles import COORDINATOR, DIRECTOR, DISPATCHER, PLANNER


class CanMonitorDossiers(HasAnyRole):
    allowed_roles = (DIRECTOR, PLANNER)


class CanReadDirection(HasAnyRole):
    allowed_roles = (DIRECTOR,)


class CanReadBonuses(HasAnyRole):
    allowed_roles = (DIRECTOR, DISPATCHER)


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
