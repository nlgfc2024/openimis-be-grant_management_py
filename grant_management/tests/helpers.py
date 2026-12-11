from social_protection.models import Beneficiary, BeneficiaryStatus
from social_protection.services import BeneficiaryService
from social_protection.tests.test_helpers import create_benefit_plan, create_individual

from grant_management.protected_fields import applying_plan_decision


def create_programme(user, code, json_ext=None, plan_type="INDIVIDUAL"):
    return create_benefit_plan(
        user.username,
        payload_override={"code": code, "type": plan_type, "max_beneficiaries": None,
                          "json_ext": json_ext or {}},
    )


def create_participant(user, benefit_plan, first_name, json_ext=None, location=None):
    individual = create_individual(user.username, payload_override={"first_name": first_name, "location": location})
    with applying_plan_decision():
        result = BeneficiaryService(user).create({
            "individual_id": individual.id,
            "benefit_plan_id": benefit_plan.id,
            "status": BeneficiaryStatus.ACTIVE,
            "json_ext": json_ext or {},
        })
    assert result.get("success"), result
    return Beneficiary.objects.get(uuid=result["data"]["uuid"])
