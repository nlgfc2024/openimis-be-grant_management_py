"""Shared beneficiary grant fields and grant types."""

CASH = "CASH"
EQUIPMENT = "EQUIPMENT"
SERVICE = "SERVICE"
GRANT_TYPES = (CASH, EQUIPMENT, SERVICE)
IN_KIND_TYPES = (EQUIPMENT, SERVICE)

GRANT_COMPONENT_CASH = "cash"
GRANT_COMPONENT_IN_KIND = "in_kind"
GRANT_COMPONENTS = (GRANT_COMPONENT_CASH, GRANT_COMPONENT_IN_KIND)

GRANT_TYPES_KEY = "grant_types"
APPROVED_GRANT_AMOUNT_KEY = "approved_grant_amount"
ALLOWED_GRANT_TYPES_KEY = "allowed_grant_types"
BUSINESS_PLAN_DOCUMENT_KEY = "business_plan_document_id"
LEGACY_BUSINESS_PLAN_REFERENCE_KEY = "business_plan_reference"
APPROVED = "APPROVED"
REJECTED = "REJECTED"


def tranche_amount_key(tranche, grant_type):
    return "tranche_%s_%s_amount" % (tranche, grant_type.lower())
