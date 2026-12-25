from core.permissions import HasAnyRole
from core.roles import DISPATCHER, PLANNER


class CanReadOperations(HasAnyRole):
    allowed_roles = (PLANNER, DISPATCHER)


class CanCreateOperations(HasAnyRole):
    allowed_roles = (PLANNER,)
