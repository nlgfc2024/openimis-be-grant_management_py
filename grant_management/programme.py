"""Grant settings stored on a BenefitPlan."""

from dataclasses import dataclass

from django.core.exceptions import ValidationError

from grant_management.constants import ALLOWED_GRANT_TYPES_KEY, GRANT_TYPES


def allowed_grant_types_from_benefit_plan(benefit_plan, errors=None):
    """Return allowed grant types in stable order, appending configuration errors."""
    errors = errors if errors is not None else []
    json_ext = benefit_plan.json_ext if isinstance(benefit_plan.json_ext, dict) else {}
    allowed = json_ext.get(ALLOWED_GRANT_TYPES_KEY)
    if not isinstance(allowed, list) or not allowed or len(set(allowed)) != len(allowed) \
            or any(grant_type not in GRANT_TYPES for grant_type in allowed):
        errors.append(
            "the programme's %s must list one or more of %s without repeats"
            % (ALLOWED_GRANT_TYPES_KEY, ", ".join(GRANT_TYPES))
        )
        return ()
    return tuple(grant_type for grant_type in GRANT_TYPES if grant_type in allowed)


def require_allowed_grant_types(benefit_plan):
    errors = []
    allowed = allowed_grant_types_from_benefit_plan(benefit_plan, errors)
    if errors:
        raise ValidationError("; ".join(errors))
    return allowed


@dataclass(frozen=True)
class GrantProgrammeSettings:
    allowed_grant_types: tuple

    @classmethod
    def from_benefit_plan(cls, benefit_plan, errors):
        return cls(allowed_grant_types=allowed_grant_types_from_benefit_plan(benefit_plan, errors))
