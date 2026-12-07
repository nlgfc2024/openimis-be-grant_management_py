"""What has been paid of a beneficiary's grant, read from payroll.

The attendance-grant calculation rule records each benefit it creates under the
benefit's ``json_ext["attendance_grant"]``: the tranche, the part paid
(``grant_component``) and the split of the tranche share per grant type. Grant
management reads those records to freeze a grant once payment starts and to accept a
utilization assessment only after tranche one is paid in full; the rule reads them to
pay tranche two.
"""
from decimal import Decimal, InvalidOperation

from grant_management.constants import GRANT_COMPONENT_CASH, GRANT_COMPONENT_IN_KIND, IN_KIND_TYPES

BENEFIT_RECORD_KEY = "attendance_grant"


def tranche_one_benefits(benefit_plan_id, beneficiary_ids=None):
    """tranche_benefits for tranche one."""
    return tranche_benefits(benefit_plan_id, 1, beneficiary_ids)


def tranche_benefits(benefit_plan_id, tranche, beneficiary_ids=None):
    """{beneficiary ID (Bill subject): [recorded tranche]} for the programme's attendance-grant
    benefits of ``tranche`` that were not rejected or deleted, optionally only for
    ``beneficiary_ids``. Each record is the benefit's ``attendance_grant`` block with its
    status as ``_status``.

    Each benefit records its own part and tranche, so they are found under any payment
    plan of the programme, including a deleted or changed one.
    """
    from payroll.models import BenefitAttachment, BenefitConsumptionStatus

    attachments = BenefitAttachment.objects.filter(
        is_deleted=False,
        benefit__is_deleted=False,
        benefit__payrollbenefitconsumption__is_deleted=False,
        benefit__payrollbenefitconsumption__payroll__is_deleted=False,
        benefit__payrollbenefitconsumption__payroll__payment_plan__benefit_plan_id=benefit_plan_id,
        **{"benefit__json_ext__%s__tranche" % BENEFIT_RECORD_KEY: tranche},
    ).exclude(benefit__status=BenefitConsumptionStatus.REJECTED)
    if beneficiary_ids is not None:
        attachments = attachments.filter(
            bill__subject_id__in=[str(beneficiary_id) for beneficiary_id in beneficiary_ids])
    records = {}
    for subject_id, json_ext, status in attachments.values_list(
            "bill__subject_id", "benefit__json_ext", "benefit__status").distinct():
        record = (json_ext or {}).get(BENEFIT_RECORD_KEY)
        if isinstance(record, dict):
            records.setdefault(str(subject_id), []).append({**record, "_status": status})
    return records


def tranche_one_shortfall(records):
    """Why the beneficiary's tranche one, its recorded benefits (tranche_benefits), is not
    paid in full, or None.

    Every part of the recorded split with a non-zero amount, cash and in-kind, needs its
    own benefit: a part never paid, or whose benefit was rejected or deleted, leaves the
    tranche incomplete. Every benefit must then be RECONCILED.
    """
    from payroll.models import BenefitConsumptionStatus

    if not records:
        return "no tranche-one payment of the programme"
    record = records[0]
    parts = {
        GRANT_COMPONENT_CASH: _amount(record.get("cash_amount")),
        GRANT_COMPONENT_IN_KIND: sum(
            (_amount(record.get("%s_amount" % grant_type.lower())) for grant_type in IN_KIND_TYPES),
            Decimal("0")),
    }
    paid_components = {item.get("grant_component") for item in records}
    missing = ["%s (%s)" % (component, amount) for component, amount in parts.items()
               if amount > 0 and component not in paid_components]
    if missing:
        return "tranche one has no benefit for its %s part" % " and ".join(missing)
    unreconciled = [item for item in records if item.get("_status") != BenefitConsumptionStatus.RECONCILED]
    if unreconciled:
        return "tranche one is not reconciled yet (%s of %s part(s) not RECONCILED)" % (
            len(unreconciled), len(records))
    return None


def _amount(value):
    """A recorded amount to the cent, as the rule recorded it; anything else counts as 0."""
    if value is None or isinstance(value, bool):
        return Decimal("0.00")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("0.00")
    return number.quantize(Decimal("0.01")) if number.is_finite() else Decimal("0.00")
