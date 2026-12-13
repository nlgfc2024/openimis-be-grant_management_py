import datetime
import json
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core.models import ModuleConfiguration
from core.test_helpers import LogInHelper
from social_protection.apps import SocialProtectionConfig
from tasks_management.models import Task, TaskExecutor, TaskGroup
from tasks_management.services import TaskService

from grant_management.apps import GrantManagementConfig
from grant_management.constants import BUSINESS_PLAN_DOCUMENT_KEY
from grant_management.document_cleanup import remove_unused_business_plan_documents
from grant_management.models import BusinessPlanDocument
from grant_management.plan_approval import TASK_SOURCE, PlanApprovalService
from grant_management.scheduled_tasks import schedule_tasks
from grant_management.tests.helpers import create_participant, create_programme
from grant_management.tests.test_grant_upload import upload_rows
from grant_management.tests.test_protected_fields import user_with


def past_retention():
    """A time when every document uploaded so far is older than the retention age."""
    return timezone.now() + datetime.timedelta(days=GrantManagementConfig.business_plan_document_retention_days + 1)


@patch.object(SocialProtectionConfig, "enable_maker_checker_for_beneficiary_update", False)
class BusinessPlanDocumentCleanupTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = LogInHelper().get_or_create_user_api()
        cls.benefit_plan = create_programme(cls.admin, "AGCLEAN", json_ext={"allowed_grant_types": ["CASH"]})
        cls.maker = user_with("ag_clean_maker", "gql_plans_and_grants_perms")
        cls.checker = user_with("ag_clean_checker", "gql_plan_approval_perms")
        group = TaskGroup(code="AG cleanup approvals", completion_policy="ANY",
                          json_ext={"task_sources": [TASK_SOURCE]})
        group.save(user=cls.admin)
        TaskExecutor(user=cls.checker, task_group=group).save(user=cls.admin)

    def setUp(self):
        storage = TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        media = override_settings(MEDIA_ROOT=storage.name)
        media.enable()
        self.addCleanup(media.disable)
        self.beneficiary = create_participant(self.admin, self.benefit_plan, "Planner")

    def document(self, beneficiary=None):
        beneficiary = beneficiary or self.beneficiary
        document = BusinessPlanDocument(
            benefit_plan_id=beneficiary.benefit_plan_id, beneficiary_id=beneficiary.id,
            beneficiary_type=BusinessPlanDocument.BeneficiaryType.INDIVIDUAL,
            original_filename="plan.pdf", content_type="application/pdf", size=13, uploaded_by=self.maker)
        document.file.save("plan.pdf", ContentFile(b"%PDF-1.7 plan"), save=False)
        document.save()
        return document

    def submit(self, document, beneficiary=None):
        beneficiary = beneficiary or self.beneficiary
        PlanApprovalService(self.maker).submit(
            beneficiary, {"approved_grant_amount": 1000, BUSINESS_PLAN_DOCUMENT_KEY: str(document.id)})
        return Task.objects.get(entity_id=str(beneficiary.id), status=Task.Status.ACCEPTED)

    def decide(self, task, decision):
        result = TaskService(self.checker).resolve_task({
            "id": task.id, "business_status": {str(self.checker.id): decision},
            "additional_data": {"reason": "Incomplete plan"} if decision == "FAILED" else None,
        })
        self.assertTrue(result.get("success"), result)

    def cleanup(self, now=None):
        return remove_unused_business_plan_documents(now or past_retention())

    def assertRemoved(self, document):
        self.assertFalse(BusinessPlanDocument.objects.filter(id=document.id).exists())
        self.assertFalse(document.file.storage.exists(document.file.name))

    def assertKept(self, document):
        self.assertTrue(BusinessPlanDocument.objects.filter(id=document.id).exists())
        self.assertTrue(document.file.storage.exists(document.file.name))

    def test_a_document_never_submitted_is_removed_once_past_the_retention_age(self):
        document = self.document()
        self.assertEqual(remove_unused_business_plan_documents(), 0)
        self.assertKept(document)
        with self.assertLogs("grant_management.document_cleanup", "INFO") as logs:
            self.assertEqual(self.cleanup(), 1)
        self.assertRemoved(document)
        self.assertIn("Removed unused business plan document %s" % document.id, logs.output[0])

    def test_a_document_replaced_before_submission_is_removed_and_the_approved_one_kept(self):
        replaced, submitted = self.document(), self.document()
        self.decide(self.submit(submitted), "APPROVED")
        self.assertEqual(self.cleanup(), 1)
        self.assertRemoved(replaced)
        self.assertKept(submitted)

    def test_an_approved_document_is_kept_after_a_newer_plan_replaces_it(self):
        first, second = self.document(), self.document()
        self.decide(self.submit(first), "APPROVED")
        self.decide(self.submit(second), "APPROVED")
        self.beneficiary.refresh_from_db()
        self.assertEqual(self.beneficiary.json_ext[BUSINESS_PLAN_DOCUMENT_KEY], str(second.id))
        self.assertEqual(self.cleanup(), 0)
        self.assertKept(first)

    def test_a_document_waiting_for_approval_is_kept_until_it_is_rejected(self):
        document = self.document()
        task = self.submit(document)
        self.assertEqual(self.cleanup(), 0)
        self.assertKept(document)
        self.decide(task, "FAILED")
        self.assertEqual(self.cleanup(), 1)
        self.assertRemoved(document)

    def test_a_document_in_a_waiting_grant_upload_is_kept_until_the_upload_is_rejected(self):
        document = self.document()
        upload, summary = upload_rows(self.maker, self.benefit_plan, {
            "ID": str(self.beneficiary.id), "approved_grant_amount": 1000,
            BUSINESS_PLAN_DOCUMENT_KEY: str(document.id)})
        self.assertEqual(summary["tasks"], 1)
        self.assertEqual(self.cleanup(), 0)
        self.assertKept(document)
        self.decide(Task.objects.get(entity_id=str(upload.id)), "FAILED")
        self.assertEqual(self.cleanup(), 1)
        self.assertRemoved(document)

    def test_a_document_whose_file_is_already_gone_is_still_removed(self):
        document = self.document()
        document.file.storage.delete(document.file.name)
        self.assertEqual(self.cleanup(), 1)
        self.assertFalse(BusinessPlanDocument.objects.filter(id=document.id).exists())

    def test_a_document_whose_file_cannot_be_deleted_is_kept_for_the_next_run(self):
        document = self.document()
        with patch.object(FileSystemStorage, "delete", side_effect=PermissionError("read-only")), \
                self.assertLogs("grant_management.document_cleanup", "WARNING"):
            self.assertEqual(self.cleanup(), 0)
        self.assertKept(document)
        self.assertEqual(self.cleanup(), 1)
        self.assertRemoved(document)

    def test_the_retention_age_comes_from_the_module_configuration(self):
        document = self.document()
        with patch.object(GrantManagementConfig, "business_plan_document_retention_days", 3):
            self.assertEqual(self.cleanup(timezone.now() + datetime.timedelta(days=2)), 0)
            self.assertEqual(self.cleanup(timezone.now() + datetime.timedelta(days=4)), 1)
        self.assertRemoved(document)


class DocumentCleanupSettingsTest(SimpleTestCase):
    def validate(self, config):
        GrantManagementConfig.validate_configuration(ModuleConfiguration(config=json.dumps(config)))

    def test_the_retention_age_is_a_whole_number_of_days(self):
        self.validate({"business_plan_document_retention_days": 7})
        for days in (0, -1, 1.5, "7", True, None):
            with self.subTest(days=days), self.assertRaises(ValidationError):
                self.validate({"business_plan_document_retention_days": days})

    def test_the_cleanup_runs_daily(self):
        scheduler = MagicMock()
        schedule_tasks(scheduler)
        function = scheduler.add_job.call_args.args[0]
        self.assertIs(function, remove_unused_business_plan_documents)
        self.assertEqual(scheduler.add_job.call_args.kwargs["id"], "grant_management_business_plan_document_cleanup")
