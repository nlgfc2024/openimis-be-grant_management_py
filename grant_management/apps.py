from django.apps import AppConfig


MODULE_NAME = "grant_management"

DEFAULT_CONFIG = {
    "gql_plans_and_grants_perms": ["210001"],
    "gql_utilization_assessment_perms": ["210002"],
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

        config = ModuleConfiguration.get_or_default(MODULE_NAME, DEFAULT_CONFIG)
        for field in DEFAULT_CONFIG:
            if field in config:
                setattr(type(self), field, config[field])