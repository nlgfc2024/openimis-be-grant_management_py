import json
import logging

from django.apps import AppConfig
from django.core.exceptions import ValidationError

from core.module_config_registry import register_reloader, register_validator

logger = logging.getLogger(__name__)

MODULE_NAME = "grant_management"

DEFAULT_CONFIG = {
    # Right to submit a beneficiary's grant types, amounts and business plan for approval.
    "gql_plans_and_grants_perms": ["210001"],
    # Right to set or change a beneficiary's utilization assessment.
    "gql_utilization_assessment_perms": ["210002"],
    # Right to approve or reject a submitted business plan (plan status, approval
    # date, approver and rejection reason).
    "gql_plan_approval_perms": ["210003"],
}


class GrantManagementConfig(AppConfig):
    name = MODULE_NAME
    verbose_name = "Grant management"

    gql_plans_and_grants_perms = DEFAULT_CONFIG["gql_plans_and_grants_perms"]
    gql_utilization_assessment_perms = DEFAULT_CONFIG["gql_utilization_assessment_perms"]
    gql_plan_approval_perms = DEFAULT_CONFIG["gql_plan_approval_perms"]

    def ready(self):
        from core.models import ModuleConfiguration

        from grant_management.upload import register_workflow

        self._load_config(ModuleConfiguration.get_or_default(MODULE_NAME, DEFAULT_CONFIG))
        register_reloader(MODULE_NAME, self._reload_module_config)
        register_validator(MODULE_NAME, self.validate_configuration)
        register_workflow()

    @staticmethod
    def validate_configuration(instance):
        try:
            config = json.loads(instance.config)
        except (ValueError, TypeError) as error:
            raise ValidationError({"config": "Configuration must be valid JSON."}) from error
        if not isinstance(config, dict):
            raise ValidationError({"config": "Configuration must be a JSON object."})
        for field in DEFAULT_CONFIG:
            values = config.get(field, DEFAULT_CONFIG[field])
            if not isinstance(values, list) or not values or not all(str(value).isdigit() for value in values):
                raise ValidationError({"config": "%s must be a non-empty list of right codes." % field})

    @classmethod
    def _reload_module_config(cls, instance):
        try:
            cls.validate_configuration(instance)
        except ValidationError:
            logger.exception("Rejected invalid grant management configuration; keeping previous settings")
            return
        cls._load_config(json.loads(instance.config))

    @classmethod
    def _load_config(cls, config):
        config = {**DEFAULT_CONFIG, **(config or {})}
        for field in DEFAULT_CONFIG:
            setattr(cls, field, config[field])
