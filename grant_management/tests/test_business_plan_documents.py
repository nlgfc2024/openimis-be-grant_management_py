from tempfile import TemporaryDirectory

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from grant_management.documents import business_plan_document, upload_business_plan_document
from grant_management.models import BusinessPlanDocument
from grant_management.plan_approval import (
    INDIVIDUAL_BENEFICIARY, TASK_SOURCE, UPLOAD_BUSINESS_EVENT, PlanApprovalService,
)
from grant_management.constants import BUSINESS_PLAN_DOCUMENT_KEY
from grant_management.tests.helpers import create_participant, create_programme
from grant_management.tests.test_protected_fields import user_with
from core.test_helpers import LogInHelper
from individual.models import IndividualDataSourceUpload
from tasks_management.models import Task, TaskExecutor, TaskGroup


class BusinessPlanDocumentApiTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = LogInHelper().get_or_create_user_api()
        cls.benefit_plan = create_programme(cls.admin, "AGDOC", json_ext={"allowed_grant_types": ["CASH"]})
        cls.beneficiary = create_participant(cls.admin, cls.benefit_plan, "Document owner")
        cls.maker = user_with("ag_doc_maker", "gql_plans_and_grants_perms")
        cls.checker = user_with("ag_doc_checker", "gql_plan_approval_perms")
        cls.unentitled = user_with("ag_doc_unentitled")
        cls.group = TaskGroup(
            code="AG document approvals", completion_policy="ANY",
            json_ext={"task_sources": [TASK_SOURCE]})
        cls.group.save(user=cls.admin)
        TaskExecutor(user=cls.checker, task_group=cls.group).save(user=cls.admin)

    def setUp(self):
        self.storage = TemporaryDirectory()
        self.settings = override_settings(MEDIA_ROOT=self.storage.name)
        self.settings.enable()
        self.addCleanup(self.settings.disable)
        self.addCleanup(self.storage.cleanup)
        self.factory = APIRequestFactory()

    def upload(self, user, filename="plan.pdf", content=b"%PDF-1.7 plan"):
        request = self.factory.post("/api/grant_management/business-plan-documents/", {
            "beneficiary_id": str(self.beneficiary.id),
            "is_group": "false",
            "file": SimpleUploadedFile(filename, content, content_type="application/pdf"),
        }, format="multipart")
        force_authenticate(request, user=user)
        return upload_business_plan_document(request)

    def test_a_plan_maker_can_upload_and_open_a_private_pdf(self):
        uploaded = self.upload(self.maker)
        self.assertEqual(uploaded.status_code, 201)
        document = BusinessPlanDocument.objects.get(id=uploaded.data["document_id"])
        self.assertEqual(document.beneficiary_id, self.beneficiary.id)
        self.assertEqual(document.benefit_plan_id, self.benefit_plan.id)
        self.assertTrue(document.file.name.startswith("grant_management/business_plans/"))

        request = self.factory.get(
            f"/api/grant_management/business-plan-documents/{document.id}/")
        force_authenticate(request, user=self.maker)
        response = business_plan_document(request, document.id)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response["Content-Disposition"].startswith("inline"))
        self.assertEqual(b"".join(response.streaming_content), b"%PDF-1.7 plan")

    def test_upload_requires_the_grant_permission(self):
        response = self.upload(self.unentitled)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(BusinessPlanDocument.objects.exists())

    def test_only_pdf_business_plans_are_accepted(self):
        for filename, content in (
            ("plan.txt", b"plan"),
            ("plan.doc", b"\xd0\xcf\x11\xe0 word"),
            ("plan.docx", b"PK\x03\x04 word"),
            ("plan.pdf", b"PK\x03\x04 a renamed docx"),
        ):
            with self.subTest(filename=filename):
                response = self.upload(self.maker, filename=filename, content=content)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.data["error"], "Upload the business plan as a PDF.")
        self.assertFalse(BusinessPlanDocument.objects.exists())

    def test_a_user_without_grant_rights_cannot_open_a_document(self):
        uploaded = self.upload(self.maker)
        request = self.factory.get(
            f"/api/grant_management/business-plan-documents/{uploaded.data['document_id']}/")
        force_authenticate(request, user=self.unentitled)
        response = business_plan_document(request, uploaded.data["document_id"])
        self.assertEqual(response.status_code, 404)

    def test_an_approval_task_executor_can_open_the_submitted_document(self):
        uploaded = self.upload(self.maker)
        PlanApprovalService(self.maker).submit(self.beneficiary, {
            BUSINESS_PLAN_DOCUMENT_KEY: uploaded.data["document_id"],
        })
        task = Task.objects.get(entity_id=str(self.beneficiary.id), business_event=TASK_SOURCE)
        self.assertEqual(task.task_group_id, self.group.id)

        request = self.factory.get(
            f"/api/grant_management/business-plan-documents/{uploaded.data['document_id']}/")
        force_authenticate(request, user=self.checker)
        response = business_plan_document(request, uploaded.data["document_id"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"%PDF-1.7 plan")

    def test_an_upload_approval_executor_can_open_a_document_in_the_file(self):
        uploaded = self.upload(self.maker)
        upload = IndividualDataSourceUpload(source_name="grants.csv", source_type="beneficiary import")
        upload.save(username=self.admin.login_name)
        PlanApprovalService(self.maker).submit_upload(upload, self.benefit_plan, INDIVIDUAL_BENEFICIARY, [{
            "id": str(self.beneficiary.id),
            "incoming_data": {BUSINESS_PLAN_DOCUMENT_KEY: uploaded.data["document_id"]},
            "current_data": {},
        }])
        task = Task.objects.get(entity_id=str(upload.id), business_event=UPLOAD_BUSINESS_EVENT)
        self.assertEqual(task.task_group_id, self.group.id)

        request = self.factory.get(
            f"/api/grant_management/business-plan-documents/{uploaded.data['document_id']}/")
        force_authenticate(request, user=self.checker)
        response = business_plan_document(request, uploaded.data["document_id"])
        self.assertEqual(response.status_code, 200)

        # An approver outside the task group still can't open it.
        outsider = user_with("ag_doc_other_checker", "gql_plan_approval_perms")
        force_authenticate(request, user=outsider)
        self.assertEqual(business_plan_document(request, uploaded.data["document_id"]).status_code, 404)
