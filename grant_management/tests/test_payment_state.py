from decimal import InvalidOperation

from django.test import SimpleTestCase
from payroll.models import BenefitConsumptionStatus

from grant_management.payment_state import tranche_one_shortfall

RECONCILED = BenefitConsumptionStatus.RECONCILED


def record(component, **values):
    return {"tranche": 1, "grant_component": component, "_status": RECONCILED, **values}


class TrancheOneShortfallTest(SimpleTestCase):
    def test_a_tranche_paid_in_full_has_no_shortfall(self):
        split = {"grant_types": ["CASH", "EQUIPMENT"], "cash_amount": "300.00", "equipment_amount": "200.00"}
        self.assertIsNone(tranche_one_shortfall([record("cash", **split), record("in_kind", **split)]))

    def test_a_part_with_no_benefit_is_a_shortfall(self):
        split = {"grant_types": ["CASH", "EQUIPMENT"], "cash_amount": "300.00", "equipment_amount": "200.00"}
        self.assertEqual(tranche_one_shortfall([record("cash", **split)]),
                         "tranche one has no benefit for its in_kind (200.00) part")

    def test_amounts_of_grant_types_the_beneficiary_does_not_have_are_ignored(self):
        # A cash-only grant pays no in-kind part, whatever else the record carries.
        split = {"grant_types": ["CASH"], "cash_amount": "300.00", "equipment_amount": "200.00"}
        self.assertIsNone(tranche_one_shortfall([record("cash", **split)]))

    def test_a_malformed_recorded_amount_raises(self):
        split = {"grant_types": ["CASH", "EQUIPMENT"], "cash_amount": "300.00", "equipment_amount": "two hundred"}
        with self.assertRaises(InvalidOperation):
            tranche_one_shortfall([record("cash", **split)])
