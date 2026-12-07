import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

import grant_management.models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="BusinessPlanDocument",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("benefit_plan_id", models.UUIDField(db_index=True)),
                ("beneficiary_id", models.UUIDField(db_index=True)),
                ("beneficiary_type", models.CharField(choices=[("INDIVIDUAL", "Individual"), ("GROUP", "Group")], max_length=16)),
                ("file", models.FileField(max_length=512, upload_to=grant_management.models.business_plan_upload_path)),
                ("original_filename", models.CharField(max_length=255)),
                ("content_type", models.CharField(max_length=128)),
                ("size", models.PositiveBigIntegerField()),
                ("uploaded_at", models.DateTimeField(auto_now_add=True)),
                ("uploaded_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "db_table": "grant_management_business_plan_document",
                "indexes": [models.Index(fields=["beneficiary_type", "beneficiary_id"], name="ag_plan_doc_beneficiary")],
            },
        ),
    ]
