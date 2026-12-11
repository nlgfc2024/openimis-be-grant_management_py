import datetime
from unittest.mock import patch

from django.test import TestCase

from core.test_helpers import LogInHelper
from individual.models import IndividualDataSource, IndividualDataSourceUpload
from social_protection.apps import SocialProtectionConfig
from social_protection.models import Beneficiary, BeneficiaryStatus, GroupBeneficiary
from social_protection.tests.test_helpers import create_group
from tasks_management.models import Task, TaskExecutor, TaskGroup
from tasks_management.services import TaskService
from workflow.exceptions import PythonWorkflowHandlerException
from workflow.systems.python import PythonWorkflowAdaptor

from grant_management.models import BusinessPlanDocument
from grant_management.plan_approval import (
    TASK_SOURCE,
    UPLOAD_BUSINESS_EVENT,
    PlanApprovalService,
    beneficiary_label,
)
from grant_management.tests.helpers import create_participant, create_programme
from grant_management.protected_fields import GRANT_KEYS, tranche_one_shortfall_of
from grant_management.constants import BUSINESS_PLAN_DOCUMENT_KEY
from grant_management.tests.test_protected_fields import TrancheOnePaidMixin, user_with
from grant_management.upload import (
    WORKFLOW_GROUP,
    WORKFLOW_NAME,
    process_grant_and_utilization_update,
)

ASSESSED = {"utilization_assessed_on": "2026-11-02", "utilization_assessed_by": "Officer"}


def upload_rows(user, benefit_plan, *rows):
    upload = IndividualDataSourceUpload(source_name="grants.csv", source_type="beneficiary import")
    upload.save(username=user.login_name)
    for row in rows:
        IndividualDataSource(upload=upload, json_ext=row, validations={}).save(username=user.login_name)
    summary = process_grant_and_utilization_update(user.id, benefit_plan.id, upload.id)
    upload.refresh_from_db()
    return upload, summary


def row_errors(upload):
    return {
        str(row.json_ext.get("ID")): row.validations.get("validation_errors")
        for row in IndividualDataSource.objects.filter(upload=upload)
    }


@patch.object(SocialProtectionConfig, "enable_maker_checker_for_beneficiary_update", False)
class GrantUploadTest(TestCase):
    """Grant files go for approval as one task; an RMEP-like INDIVIDUAL programme."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = LogInHelper().get_or_create_user_api()
        cls.benefit_plan = create_programme(cls.admin, 'AGUPL', json_ext={"allowed_grant_types": ["CASH", "EQUIPMENT"]})
        cls.maker = user_with("ag_upl_maker", "gql_plans_and_grants_perms")
        cls.checker = user_with("ag_upl_checker", "gql_plan_approval_perms")
        cls.assessor = user_with("ag_upl_assessor", "gql_utilization_assessment_perms")
        group = TaskGroup(code="AG upload approvals", completion_policy="ANY", json_ext={"task_sources": [TASK_SOURCE]})
        group.save(user=cls.admin)
        TaskExecutor(user=cls.checker, task_group=group).save(user=cls.admin)

    def setUp(self):
        self.beneficiary = create_participant(self.admin, self.benefit_plan, 'Uploaded', {"note": "keep"})
        self.other = create_participant(self.admin, self.benefit_plan, 'Other', {"approved_grant_amount": 900})
        self.beneficiaries = {str(self.beneficiary.id): self.beneficiary, str(self.other.id): self.other}
        self.documents = {}

    def upload(self, *rows, user=None):
        rows = [dict(row) for row in rows]
        for row in rows:
            beneficiary = self.beneficiaries.get(str(row.get("ID")))
            is_grant_row = any(
                key in GRANT_KEYS and value is not None and (not isinstance(value, str) or value.strip())
                for key, value in row.items()
            )
            if beneficiary is not None and is_grant_row:
                row.setdefault(BUSINESS_PLAN_DOCUMENT_KEY, self.document_id(beneficiary))
        return upload_rows(user or self.maker, self.benefit_plan, *rows)

    def document_id(self, beneficiary):
        beneficiary_id = str(beneficiary.id)
        if beneficiary_id not in self.documents:
            document = BusinessPlanDocument.objects.create(
                benefit_plan_id=beneficiary.benefit_plan_id,
                beneficiary_id=beneficiary.id,
                beneficiary_type=BusinessPlanDocument.BeneficiaryType.INDIVIDUAL,
                file="grant_management/business_plans/test-%s.pdf" % beneficiary.id,
                original_filename="business-plan.pdf", content_type="application/pdf", size=16,
                uploaded_by=self.admin,
            )
            self.documents[beneficiary_id] = str(document.id)
        return self.documents[beneficiary_id]

    def task(self, upload):
        return Task.objects.get(entity_id=str(upload.id), business_event=UPLOAD_BUSINESS_EVENT)

    def decide(self, task, decision="APPROVED", additional_data=None):
        return TaskService(self.checker).resolve_task({
            "id": task.id, "business_status": {str(self.checker.id): decision}, "additional_data": additional_data,
        })

    def test_the_workflow_is_offered_in_the_beneficiary_upload_dialog_group(self):
        workflows = PythonWorkflowAdaptor.get_workflows(WORKFLOW_NAME, WORKFLOW_GROUP)["data"]["workflows"]
        self.assertEqual([workflow.name for workflow in workflows], [WORKFLOW_NAME])

    def test_a_grant_file_becomes_one_approval_task_and_changes_nothing_yet(self):
        upload, summary = self.upload(
            {"ID": str(self.beneficiary.id), "grant_types": "cash; EQUIPMENT", "approved_grant_amount": "1000",
             "tranche_1_equipment_amount": 500.0},
            {"ID": str(self.other.id), BUSINESS_PLAN_DOCUMENT_KEY: self.document_id(self.other)},
        )
        self.assertEqual((upload.status, summary), ("WAITING_FOR_VERIFICATION", {"applied": 0, "tasks": 1, "invalid": 0}))
        task = self.task(upload)
        self.assertEqual(task.status, Task.Status.ACCEPTED)
        self.assertEqual({row["id"]: row["incoming_data"] for row in task.data["rows"]}, {
            str(self.beneficiary.id): {"grant_types": ["CASH", "EQUIPMENT"], "approved_grant_amount": 1000,
                                       "tranche_1_equipment_amount": 500,
                                       BUSINESS_PLAN_DOCUMENT_KEY: self.document_id(self.beneficiary)},
            str(self.other.id): {BUSINESS_PLAN_DOCUMENT_KEY: self.document_id(self.other)},
        })
        self.assertEqual(task.data["rows"][0]["label"], beneficiary_label(self.beneficiary))
        self.beneficiary.refresh_from_db()
        self.assertEqual(self.beneficiary.json_ext, {"note": "keep"})

    def test_a_grant_file_without_a_business_plan_document_is_accepted(self):
        upload, summary = upload_rows(
            self.maker, self.benefit_plan,
            {"ID": str(self.beneficiary.id), "approved_grant_amount": 1000},
        )
        self.assertEqual((upload.status, summary), ("WAITING_FOR_VERIFICATION", {"applied": 0, "tasks": 1, "invalid": 0}))
        self.assertEqual(self.task(upload).data["rows"][0]["incoming_data"], {"approved_grant_amount": 1000})

    def test_a_grant_file_with_another_beneficiarys_document_is_rejected(self):
        upload, summary = self.upload({
            "ID": str(self.beneficiary.id), "approved_grant_amount": 1000,
            BUSINESS_PLAN_DOCUMENT_KEY: self.document_id(self.other),
        })
        self.assertEqual((upload.status, summary), ("FAIL", {"applied": 0, "tasks": 0, "invalid": 1}))
        self.assertEqual(row_errors(upload)[str(self.beneficiary.id)], [{
            "field_name": BUSINESS_PLAN_DOCUMENT_KEY,
            "note": "must be an uploaded business plan document for this beneficiary",
        }])

    def test_a_document_id_is_stored_in_canonical_form(self):
        upload, summary = self.upload({
            "ID": str(self.beneficiary.id), "approved_grant_amount": 1000,
            BUSINESS_PLAN_DOCUMENT_KEY: "  %s " % self.document_id(self.beneficiary).upper(),
        })
        self.assertEqual(summary["invalid"], 0)
        incoming = self.task(upload).data["rows"][0]["incoming_data"]
        self.assertEqual(incoming[BUSINESS_PLAN_DOCUMENT_KEY], self.document_id(self.beneficiary))

    def test_a_document_id_that_is_not_an_id_is_rejected(self):
        upload, summary = self.upload({
            "ID": str(self.beneficiary.id), "approved_grant_amount": 1000, BUSINESS_PLAN_DOCUMENT_KEY: "plan.pdf",
        })
        self.assertEqual(summary["invalid"], 1)
        self.assertEqual(row_errors(upload)[str(self.beneficiary.id)], [{
            "field_name": BUSINESS_PLAN_DOCUMENT_KEY,
            "note": "must be an uploaded business plan document for this beneficiary",
        }])

    def test_approving_the_file_records_every_row_as_approved(self):
        upload, _ = self.upload(
            {"ID": str(self.beneficiary.id), "grant_types": "CASH", "approved_grant_amount": 1000},
            {"ID": str(self.other.id), BUSINESS_PLAN_DOCUMENT_KEY: self.document_id(self.other),
             "approved_grant_amount": None},
        )
        self.assertTrue(self.decide(self.task(upload))["success"])
        upload.refresh_from_db()
        self.assertEqual(upload.status, "SUCCESS")
        self.other.refresh_from_db()
        # A blank cell is not submitted, so the recorded amount stays.
        self.assertEqual(self.other.json_ext, {
            "approved_grant_amount": 900,
            BUSINESS_PLAN_DOCUMENT_KEY: self.document_id(self.other), "business_plan_status": "APPROVED",
            "plan_approved_on": datetime.date.today().isoformat(), "plan_approved_by": self.other.json_ext["plan_approved_by"],
            "plan_approved_by_id": str(self.checker.id),
        })
        self.beneficiary.refresh_from_db()
        self.assertEqual(self.beneficiary.json_ext["grant_types"], ["CASH"])

    def test_rejecting_the_file_records_the_reason_on_every_row(self):
        upload, _ = self.upload({"ID": str(self.beneficiary.id), "approved_grant_amount": 1000})
        self.assertTrue(self.decide(self.task(upload), "FAILED", {"reason": "Amounts not agreed"})["success"])
        upload.refresh_from_db()
        self.assertEqual(upload.status, "FAIL")
        self.beneficiary.refresh_from_db()
        self.assertEqual(self.beneficiary.json_ext, {
            "note": "keep", "business_plan_status": "REJECTED", "plan_rejection_reason": "Amounts not agreed",
        })

    def test_decision_columns_mixed_files_and_unknown_columns_fail_the_whole_upload(self):
        cases = {
            "Remove the columns: business_plan_status": {"business_plan_status": "APPROVED"},
            "in separate files": {"approved_grant_amount": 1000, "utilization_percentage": 80, **ASSESSED},
            "Unknown columns: first_name.": {"first_name": "X"},
            "Unknown columns: business_plan_reference.": {"business_plan_reference": "BP-3"},
        }
        for message, columns in cases.items():
            with self.subTest(message=message):
                with self.assertRaisesMessage(PythonWorkflowHandlerException, message):
                    self.upload({"ID": str(self.beneficiary.id), **columns})
        with self.assertRaisesMessage(PythonWorkflowHandlerException, "needs an ID column"):
            self.upload({"approved_grant_amount": 1000})
        self.assertFalse(Task.objects.filter(business_event=UPLOAD_BUSINESS_EVENT).exists())

    def test_columns_need_the_uploaders_rights(self):
        with self.assertRaisesMessage(PythonWorkflowHandlerException, "grant columns need the right"):
            self.upload({"ID": str(self.beneficiary.id), "approved_grant_amount": 1000}, user=self.assessor)
        with self.assertRaisesMessage(PythonWorkflowHandlerException, "utilization columns need the right"):
            self.upload({"ID": str(self.beneficiary.id), "utilization_percentage": 85, **ASSESSED}, user=self.maker)

    def test_invalid_repeated_and_waiting_rows_are_reported_and_left_out(self):
        waiting = create_participant(self.admin, self.benefit_plan, 'Waiting', {})
        self.beneficiaries[str(waiting.id)] = waiting
        PlanApprovalService(self.maker).submit(waiting, {
            "approved_grant_amount": 500, BUSINESS_PLAN_DOCUMENT_KEY: self.document_id(waiting),
        })
        unknown = "00000000-0000-0000-0000-000000000001"
        upload, summary = self.upload(
            {"ID": str(self.beneficiary.id), "approved_grant_amount": 1000.5},
            {"ID": unknown, "approved_grant_amount": 1000},
            {"ID": str(self.other.id), "approved_grant_amount": 1000},
            {"ID": str(self.other.id), "approved_grant_amount": 1200},
            {"ID": str(waiting.id), "approved_grant_amount": 700},
        )
        self.assertEqual((upload.status, summary["tasks"], summary["invalid"]), ("WAITING_FOR_VERIFICATION", 1, 4))
        errors = row_errors(upload)
        self.assertEqual(errors[str(self.beneficiary.id)], [])
        self.assertEqual(errors[unknown], [{"field_name": "ID", "note": f"'{unknown}' is not a beneficiary of this programme"}])
        self.assertEqual(errors[str(self.other.id)][0]["note"], "appears in more than one row of the file")
        self.assertEqual(errors[str(waiting.id)][0]["note"], "already has a plan approval waiting for a decision")
        self.assertEqual([row["id"] for row in self.task(upload).data["rows"]], [str(self.beneficiary.id)])
        # The beneficiary is waiting on this file now, so the form cannot submit it too.
        with self.assertRaisesMessage(Exception, "already has a plan approval waiting"):
            PlanApprovalService(self.maker).submit(self.beneficiary, {"approved_grant_amount": 1100})
        # Approving leaves the upload partly successful.
        self.decide(self.task(upload))
        upload.refresh_from_db()
        self.assertEqual(upload.status, "PARTIAL_SUCCESS")

    def test_an_upload_needs_access_to_the_programme(self):
        with patch.object(SocialProtectionConfig, "enable_benefit_plan_access_control", True, create=True):
            with self.assertRaisesMessage(PythonWorkflowHandlerException, "The upload was refused"):
                self.upload({"ID": str(self.beneficiary.id), "approved_grant_amount": 1000})

    def test_rows_whose_first_tranche_is_being_paid_cannot_change_the_grant(self):
        paid = {str(self.beneficiary.id): [{"tranche": 1, "grant_component": "cash"}]}
        with patch("grant_management.payment_state.tranche_one_benefits", return_value=paid):
            upload, _ = self.upload({"ID": str(self.beneficiary.id), "approved_grant_amount": 1000},
                                    {"ID": str(self.other.id), "approved_grant_amount": 1000})
        self.assertIn("the first tranche is already being paid", row_errors(upload)[str(self.beneficiary.id)][0]["note"])
        self.assertEqual(row_errors(upload)[str(self.other.id)], [])

    def test_a_paid_row_cannot_replace_its_business_plan_document(self):
        self.beneficiary.__class__.objects.filter(id=self.beneficiary.id).update(
            json_ext={**self.beneficiary.json_ext, BUSINESS_PLAN_DOCUMENT_KEY: self.document_id(self.beneficiary)})
        self.documents.pop(str(self.beneficiary.id))  # the next call uploads a second document
        replacement = self.document_id(self.beneficiary)
        paid = {str(self.beneficiary.id): [{"tranche": 1, "grant_component": "cash"}]}
        with patch("grant_management.payment_state.tranche_one_benefits", return_value=paid):
            upload, _ = self.upload({"ID": str(self.beneficiary.id), BUSINESS_PLAN_DOCUMENT_KEY: replacement})
        self.assertEqual(row_errors(upload)[str(self.beneficiary.id)], [{
            "field_name": BUSINESS_PLAN_DOCUMENT_KEY,
            "note": "the first tranche is already being paid, so these can no longer change: %s"
                    % BUSINESS_PLAN_DOCUMENT_KEY,
        }])

    def test_an_approval_that_fails_midway_saves_no_row(self):
        upload, _ = self.upload({"ID": str(self.beneficiary.id), "approved_grant_amount": 1000},
                                {"ID": str(self.other.id), "approved_grant_amount": 1100})
        original_save, calls = Beneficiary.save, []

        def failing_second_save(instance, *args, **kwargs):
            calls.append(instance.id)
            if len(calls) == 2:
                raise RuntimeError("storage failed")
            return original_save(instance, *args, **kwargs)

        with patch.object(Beneficiary, "save", failing_second_save):
            self.decide(self.task(upload))
        upload.refresh_from_db()
        self.assertEqual(upload.status, "FAIL")
        self.beneficiary.refresh_from_db()
        self.assertNotIn("approved_grant_amount", self.beneficiary.json_ext)

    def test_rows_are_checked(self):
        upload, summary = self.upload(
            {"ID": str(self.beneficiary.id), "grant_types": "EQUIPMENT", "tranche_1_cash_amount": 100},
            {"ID": str(self.other.id), "tranche_1_cash_amount": -1, "grant_types": "CASH;SERVICE"},
        )
        self.assertEqual((upload.status, summary["invalid"]), ("FAIL", 2))
        errors = row_errors(upload)
        self.assertEqual({error["note"] for error in errors[str(self.beneficiary.id)]}, {
            "is not zero but CASH is not one of the grant types",
        })
        self.assertEqual({error["field_name"] for error in errors[str(self.other.id)]},
                         {"tranche_1_cash_amount", "grant_types"})

    def test_tranche_two_amounts_are_not_uploaded(self):
        with self.assertRaisesMessage(PythonWorkflowHandlerException, "Remove the columns: tranche_2_cash_amount"):
            self.upload({"ID": str(self.beneficiary.id), "tranche_2_cash_amount": 300})

    def test_a_row_without_grant_details_is_reported(self):
        upload, _ = self.upload({"ID": str(self.beneficiary.id), "approved_grant_amount": " "},
                                {"ID": str(self.other.id),
                                 BUSINESS_PLAN_DOCUMENT_KEY: self.document_id(self.other)})
        self.assertEqual(row_errors(upload)[str(self.beneficiary.id)][0]["note"], "has no grant details to submit")


@patch.object(SocialProtectionConfig, "enable_maker_checker_for_beneficiary_update", False)
class UtilizationUploadTest(TrancheOnePaidMixin, TestCase):
    """Utilization files are saved directly through the beneficiary services."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = LogInHelper().get_or_create_user_api()
        cls.benefit_plan = create_programme(cls.admin, 'AGUPLU', json_ext={"allowed_grant_types": ["CASH"]})
        cls.assessor = user_with("ag_uplu_assessor", "gql_utilization_assessment_perms")

    def setUp(self):
        super().setUp()
        self.beneficiary = create_participant(self.admin, self.benefit_plan, 'Assessed', {"note": "keep"})

    def test_an_assessment_waits_for_tranche_one_to_be_paid_in_full(self):
        self.tranche_one_shortfall.side_effect = tranche_one_shortfall_of
        upload, summary = upload_rows(self.assessor, self.benefit_plan, {
            "ID": str(self.beneficiary.id), "utilization_percentage": 85, **ASSESSED})
        self.assertEqual(summary["applied"], 0)
        self.assertIn("only once tranche one is paid in full: no tranche-one payment of the programme",
                      row_errors(upload)[str(self.beneficiary.id)][0]["note"])
        self.beneficiary.refresh_from_db()
        self.assertEqual(self.beneficiary.json_ext, {"note": "keep"})

    def test_an_assessment_is_saved_with_its_numbers_and_dates(self):
        upload, summary = upload_rows(self.assessor, self.benefit_plan, {
            "ID": str(self.beneficiary.id), "utilization_percentage": "85.5", "utilization_assessed_on": 45980,
            "utilization_assessed_by": "Officer", "utilization_notes": None,
        })
        self.assertEqual((upload.status, summary), ("SUCCESS", {"applied": 1, "tasks": 0, "invalid": 0}))
        self.beneficiary.refresh_from_db()
        self.assertEqual(self.beneficiary.json_ext, {
            "note": "keep", "utilization_percentage": 85.5, "utilization_assessed_on": "2025-11-19",
            "utilization_assessed_by": "Officer",
        })

    def test_spreadsheet_dates_stored_as_epoch_milliseconds_are_converted(self):
        upload_rows(self.assessor, self.benefit_plan, {
            "ID": str(self.beneficiary.id), "utilization_confirmed": "yes",
            "utilization_assessed_on": 1790812800000, "utilization_assessed_by": "Officer",
        })
        self.beneficiary.refresh_from_db()
        self.assertEqual(self.beneficiary.json_ext["utilization_assessed_on"], "2026-10-01")
        self.assertEqual(self.beneficiary.json_ext["utilization_confirmed"], "YES")

    def test_an_assessment_needs_its_date_and_author(self):
        upload, _ = upload_rows(self.assessor, self.benefit_plan,
                                {"ID": str(self.beneficiary.id), "utilization_percentage": 80})
        self.assertIn("A utilization result needs utilization_assessed_on and utilization_assessed_by.",
                      row_errors(upload)[str(self.beneficiary.id)][0]["note"])

    def test_with_maker_checker_an_individual_row_becomes_an_update_task(self):
        # Inside the test: a method-level patch would be undone by the class-level one.
        with patch.object(SocialProtectionConfig, "enable_maker_checker_for_beneficiary_update", True):
            upload, summary = upload_rows(self.assessor, self.benefit_plan, {
                "ID": str(self.beneficiary.id), "utilization_percentage": 90, **ASSESSED})
        self.assertEqual((upload.status, summary["tasks"]), ("WAITING_FOR_VERIFICATION", 1))
        self.assertTrue(Task.objects.filter(entity_id=self.beneficiary.id, business_event="BeneficiaryService.update").exists())
        self.beneficiary.refresh_from_db()
        self.assertNotIn("utilization_percentage", self.beneficiary.json_ext)

    def test_household_rows_are_saved_directly(self):
        group_plan = create_programme(self.admin, 'AGUPLG', json_ext={"allowed_grant_types": ["CASH"]}, plan_type='GROUP')
        household = GroupBeneficiary(group=create_group(self.admin.username, {'code': 'AGUPL-HH'}),
                                     benefit_plan=group_plan, status=BeneficiaryStatus.ACTIVE, json_ext={"note": "keep"})
        household.save(user=self.admin)
        with patch.object(SocialProtectionConfig, "enable_maker_checker_for_beneficiary_update", True):
            _, summary = upload_rows(self.assessor, group_plan, {
                "ID": str(household.id), "utilization_percentage": 80, **ASSESSED})
        self.assertEqual(summary["applied"], 1)
        household.refresh_from_db()
        self.assertEqual(household.json_ext, {"note": "keep", "utilization_percentage": 80, **ASSESSED})
