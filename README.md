# openIMIS Backend Grant Management Module

Beneficiary grant-management workflows: business-plan documents, maker-checker
approval, protected grant details and tranche-utilization assessments. Payment
calculation remains in the attendance-grant rule.

## Django app

```text
grant_management
```

## Rights

- `210001`: submit grant details and business-plan documents.
- `210002`: record tranche-utilization assessments.
- `210003`: approve or reject grant plans.

The module uses the beneficiary, task, workflow and payroll domains. The attendance
grant calculation rule consumes the approved beneficiary data and payment-state
contract exposed by this module.