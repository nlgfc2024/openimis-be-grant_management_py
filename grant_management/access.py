"""Which beneficiaries a user may work on.

The plan and grant of a beneficiary follow the scoping social_protection already gives
beneficiary lists (``Beneficiary.get_queryset`` and ``GroupBeneficiary.get_queryset``):
the user's benefit plan assignments and, with ``ROW_SECURITY``, their districts
(``UserDistrict``). IMIS administrators and users whose districts cover every location
are not limited.
"""
from django.core.exceptions import PermissionDenied


def beneficiary_model(is_group):
    """GroupBeneficiary for a GROUP programme, Beneficiary for an INDIVIDUAL one."""
    from social_protection.models import Beneficiary, GroupBeneficiary

    return GroupBeneficiary if is_group else Beneficiary


def accessible_beneficiary_ids(user, model, beneficiary_ids):
    """The IDs, among ``beneficiary_ids``, of the ``model`` beneficiaries ``user`` may work on."""
    queryset = model.get_queryset(model.objects.filter(id__in=list(beneficiary_ids)), user)
    return {str(beneficiary_id) for beneficiary_id in queryset.values_list("id", flat=True)}


def can_access_beneficiary(user, beneficiary):
    return str(beneficiary.id) in accessible_beneficiary_ids(user, type(beneficiary), [beneficiary.id])


def require_beneficiary_access(user, beneficiary):
    """Raise PermissionDenied when ``beneficiary`` is outside the user's programmes or districts."""
    from social_protection.benefit_plan_access import require_benefit_plan_access

    require_benefit_plan_access(user, beneficiary.benefit_plan_id)
    if not can_access_beneficiary(user, beneficiary):
        raise PermissionDenied("This beneficiary is outside the districts you can work in.")
