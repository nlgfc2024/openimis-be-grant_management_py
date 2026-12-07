from pathlib import PurePosixPath
import uuid

from django.conf import settings
from django.db import models


def business_plan_upload_path(instance, filename):
    extension = PurePosixPath(filename.replace("\\", "/")).suffix.lower()
    return f"grant_management/business_plans/{instance.id}{extension}"


class BusinessPlanDocument(models.Model):
    class BeneficiaryType(models.TextChoices):
        INDIVIDUAL = "INDIVIDUAL", "Individual"
        GROUP = "GROUP", "Group"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    benefit_plan_id = models.UUIDField(db_index=True)
    beneficiary_id = models.UUIDField(db_index=True)
    beneficiary_type = models.CharField(max_length=16, choices=BeneficiaryType.choices)
    file = models.FileField(upload_to=business_plan_upload_path, max_length=512)
    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=128)
    size = models.PositiveBigIntegerField()
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "grant_management_business_plan_document"
        indexes = [
            models.Index(fields=["beneficiary_type", "beneficiary_id"], name="ag_plan_doc_beneficiary"),
        ]
