from core.permissions import HasAnyRole
from core.roles import DATA_ENTRY, DISPATCHER, PLANNER


class CanReadLogistics(HasAnyRole):
    allowed_roles = (DATA_ENTRY, PLANNER, DISPATCHER)
