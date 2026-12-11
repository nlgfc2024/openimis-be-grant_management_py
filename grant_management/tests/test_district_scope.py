import json
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from core.test_helpers import LogInHelper
from location.models import Location, UserDistrict
from tasks_management.models import Task

from grant_management.documents import business_plan_document, upload_business_plan_document
from grant_management.gql_mutations import RecordUtilisationAssessmentMutation, SubmitBeneficiaryPlanMutation
from grant_management.models import BusinessPlanDocument
from grant_management.plan_approval import PlanApprovalService
from grant_management.schema import Query
from grant_management.tests.helpers import create_participant, create_programme
from grant_management.tests.test_grant_upload import row_errors, upload_rows
from grant_management.tests.test_protected_fields import user_with

OUTSIDE = "outside the districts you can work in"


def create_village(suffix):
    """An R > D > W > V location chain; returns the D location (what a UserDistrict assigns) and the village."""
    chain = []
    for location_type in ("R", "D", "W", "V"):
        chain.append(Location.objects.create(
            type=location_type, code=f"AGDS-{location_type}{suffix}", name=f"Scope {location_type}{suffix}",
            parent=chain[-1] if chain else None, audit_user_id=-1))
    return chain[1], chain[-1]


@override_settings(ROW_SECURITY=True)
class DistrictScopeTest(TestCase):
    """A user works on the plan and grant of beneficiaries in their own districts only."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = LogInHelper().get_or_create_user_api()
        own_district, own_village = create_village("A")
        _, other_village = create_village("B")
        cls.benefit_plan = create_programme(cls.admin, "AGDS", json_ext={"allowed_grant_types": ["CASH"]})
        cls.inside = create_participant(cls.admin, cls.benefit_plan, "Inside", location=own_village)
        cls.outside = create_participant(cls.admin, cls.benefit_plan, "Outside", location=other_village)
        cls.officer = user_with("ag_ds_officer", "gql_plans_and_grants_perms", "gql_utilization_assessment_perms")
        UserDistrict.objects.create(user=cls.officer.i_user, location=own_district, audit_user_id=-1)

    def setUp(self):
        storage = TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        media = override_settings(MEDIA_ROOT=storage.name)
        media.enable()
        self.addCleanup(media.disable)
        self.factory = APIRequestFactory()

    def upload_document(self, user, beneficiary):
        request = self.factory.post("/api/grant_management/business-plan-documents/", {
            "beneficiary_id": str(beneficiary.id), "is_group": "false",
            "file": SimpleUploadedFile("plan.pdf", b"%PDF-1.7 plan", content_type="application/pdf"),
        }, format="multipart")
        force_authenticate(request, user=user)
        return upload_business_plan_document(request)

    def open_document(self, user, document_id):
        request = self.factory.get(f"/api/grant_management/business-plan-documents/{document_id}/")
        force_authenticate(request, user=user)
        return business_plan_document(request, document_id).status_code

    def submit(self, user, beneficiary):
        return SubmitBeneficiaryPlanMutation.async_mutate(
            user, id=beneficiary.id, is_group=False, json_ext=json.dumps({"approved_grant_amount": 1000}))

    def pending(self, user, beneficiary):
        return Query().resolve_pending_beneficiary_plan_approval(
            SimpleNamespace(context=SimpleNamespace(user=user)), beneficiary.id)

    def test_a_plan_is_uploaded_only_for_a_beneficiary_in_the_users_districts(self):
        self.assertEqual(self.upload_document(self.officer, self.inside).status_code, 201)
        self.assertEqual(self.upload_document(self.officer, self.outside).status_code, 404)
        self.assertFalse(BusinessPlanDocument.objects.filter(beneficiary_id=self.outside.id).exists())

    def test_a_plan_is_opened_only_for_a_beneficiary_in_the_users_districts(self):
        inside = self.upload_document(self.admin, self.inside).data["document_id"]
        outside = self.upload_document(self.admin, self.outside).data["document_id"]
        self.assertEqual(self.open_document(self.officer, inside), 200)
        self.assertEqual(self.open_document(self.officer, outside), 404)
        self.assertEqual(self.open_document(self.admin, outside), 200)

    def test_a_plan_is_submitted_only_for_a_beneficiary_in_the_users_districts(self):
        self.assertIsNone(self.submit(self.officer, self.inside))
        self.assertIn(OUTSIDE, str(self.submit(self.officer, self.outside)))
        self.assertFalse(Task.objects.filter(entity_id=str(self.outside.id)).exists())
        self.assertIsNone(self.submit(self.admin, self.outside))

    @patch("grant_management.utilisation.record_utilisation")
    def test_utilization_is_recorded_only_for_a_beneficiary_in_the_users_districts(self, record_utilisation):
        def assess(beneficiary):
            return RecordUtilisationAssessmentMutation.async_mutate(
                self.officer, id=beneficiary.id, is_group=False, json_ext='{"utilization_percentage": 80}')

        self.assertIsNone(assess(self.inside))
        self.assertIn(OUTSIDE, str(assess(self.outside)))
        self.assertEqual([call.args[2] for call in record_utilisation.call_args_list], [self.inside.id])

    def test_the_waiting_approval_is_read_only_for_a_beneficiary_in_the_users_districts(self):
        for beneficiary in (self.inside, self.outside):
            PlanApprovalService(self.admin).submit(beneficiary, {"approved_grant_amount": 1000})
        self.assertIsNotNone(self.pending(self.officer, self.inside))
        with self.assertRaisesMessage(Exception, OUTSIDE):
            self.pending(self.officer, self.outside)

    def test_a_grant_file_row_outside_the_users_districts_is_refused(self):
        upload, summary = upload_rows(
            self.officer, self.benefit_plan,
            {"ID": str(self.inside.id), "approved_grant_amount": 1000},
            {"ID": str(self.outside.id), "approved_grant_amount": 1000},
        )
        self.assertEqual(summary, {"applied": 0, "tasks": 1, "invalid": 1})
        self.assertEqual(row_errors(upload), {
            str(self.inside.id): [],
            str(self.outside.id): [{"field_name": "ID", "note": "%r is %s" % (str(self.outside.id), OUTSIDE)}],
        })
        task = Task.objects.get(entity_id=str(upload.id))
        self.assertEqual([row["id"] for row in task.data["rows"]], [str(self.inside.id)])
