from django.urls import path

from grant_management.documents import business_plan_document, upload_business_plan_document

urlpatterns = [
    path("business-plan-documents/", upload_business_plan_document),
    path("business-plan-documents/<uuid:document_id>/", business_plan_document),
]
