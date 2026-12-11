import logging
from pathlib import PurePosixPath
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.utils.text import get_valid_filename
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from grant_management.access import can_access_beneficiary
from grant_management.apps import GrantManagementConfig
from grant_management.models import BusinessPlanDocument
from grant_management.constants import BUSINESS_PLAN_DOCUMENT_KEY

logger = logging.getLogger(__name__)

MAX_BUSINESS_PLAN_BYTES = 25 * 1024 * 1024
# Business plans are PDF only, so every plan can be previewed in the browser.
PDF_CONTENT_TYPE = "application/pdf"
PDF_SIGNATURE = b"%PDF-"


def _beneficiary(beneficiary_id, is_group):
    from social_protection.models import Beneficiary, GroupBeneficiary

    model = GroupBeneficiary if is_group else Beneficiary
    return model.objects.filter(id=beneficiary_id, is_deleted=False).select_related("benefit_plan").first()


def _require_benefit_plan_access(user, benefit_plan_id):
    from social_protection.benefit_plan_access import require_benefit_plan_access

    require_benefit_plan_access(user, benefit_plan_id)


def _allowed_filename(filename):
    safe_name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    return get_valid_filename(safe_name)[:255]


def _is_pdf(uploaded_file):
    uploaded_file.seek(0)
    signature = uploaded_file.read(len(PDF_SIGNATURE))
    uploaded_file.seek(0)
    return signature == PDF_SIGNATURE


def business_plan_document_belongs_to(document_id, beneficiary):
    """Whether a stored plan document belongs to this beneficiary and programme."""
    try:
        document_id = UUID(str(document_id))
    except (TypeError, ValueError):
        return False
    from social_protection.models import GroupBeneficiary

    beneficiary_type = BusinessPlanDocument.BeneficiaryType.GROUP if isinstance(
        beneficiary, GroupBeneficiary) else BusinessPlanDocument.BeneficiaryType.INDIVIDUAL
    return BusinessPlanDocument.objects.filter(
        id=document_id,
        beneficiary_id=beneficiary.id,
        benefit_plan_id=beneficiary.benefit_plan_id,
        beneficiary_type=beneficiary_type,
    ).exists()


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def upload_business_plan_document(request):
    permissions = GrantManagementConfig.gql_plans_and_grants_perms or []
    if not permissions or not request.user.has_perms(permissions):
        raise PermissionDenied("Only users with the right to manage beneficiary plans and grants can upload a plan.")

    try:
        beneficiary_id = UUID(str(request.data.get("beneficiary_id", "")))
    except (TypeError, ValueError):
        return Response({"success": False, "error": "A valid beneficiary_id is required."},
                        status=status.HTTP_400_BAD_REQUEST)

    is_group = str(request.data.get("is_group", "false")).lower() in ("true", "1")
    beneficiary = _beneficiary(beneficiary_id, is_group)
    if beneficiary is None:
        raise Http404
    _require_benefit_plan_access(request.user, beneficiary.benefit_plan_id)
    if not can_access_beneficiary(request.user, beneficiary):
        raise Http404

    uploaded_file = request.FILES.get("file")
    if uploaded_file is None:
        return Response({"success": False, "error": "Choose a business plan document."},
                        status=status.HTTP_400_BAD_REQUEST)
    if uploaded_file.size <= 0 or uploaded_file.size > MAX_BUSINESS_PLAN_BYTES:
        return Response({"success": False, "error": "The document must be smaller than 25 MB."},
                        status=status.HTTP_400_BAD_REQUEST)

    filename = _allowed_filename(uploaded_file.name or "business-plan")
    if PurePosixPath(filename).suffix.lower() != ".pdf" or not _is_pdf(uploaded_file):
        return Response({"success": False, "error": "Upload the business plan as a PDF."},
                        status=status.HTTP_400_BAD_REQUEST)

    document = BusinessPlanDocument.objects.create(
        benefit_plan_id=beneficiary.benefit_plan_id,
        beneficiary_id=beneficiary.id,
        beneficiary_type=BusinessPlanDocument.BeneficiaryType.GROUP if is_group
        else BusinessPlanDocument.BeneficiaryType.INDIVIDUAL,
        file=uploaded_file,
        original_filename=filename,
        content_type=PDF_CONTENT_TYPE,
        size=uploaded_file.size,
        uploaded_by=request.user,
    )
    return Response({
        "success": True,
        "document_id": str(document.id),
        "filename": document.original_filename,
    }, status=status.HTTP_201_CREATED)


def _is_task_executor(user, task):
    if user.is_imis_admin:
        return True
    group = task.task_group
    return bool(group and not group.is_deleted
                and group.taskexecutor_set.filter(user=user, is_deleted=False).exists())


def _may_open_document(user, document, beneficiary):
    if user.is_imis_admin:
        return True
    maker_permissions = GrantManagementConfig.gql_plans_and_grants_perms or []
    if maker_permissions and user.has_perms(maker_permissions):
        return True

    approver_permissions = GrantManagementConfig.gql_plan_approval_perms or []
    if not approver_permissions or not user.has_perms(approver_permissions):
        return False
    json_ext = beneficiary.json_ext if isinstance(beneficiary.json_ext, dict) else {}
    if str(json_ext.get(BUSINESS_PLAN_DOCUMENT_KEY, "")) == str(document.id):
        return True

    # The waiting approval, submitted from the tab or in a grant upload, that proposes this document.
    from grant_management.plan_approval import pending_approval

    pending = pending_approval(beneficiary)
    if pending is None:
        return False
    task, proposed = pending
    return str(proposed.get(BUSINESS_PLAN_DOCUMENT_KEY, "")) == str(document.id) and _is_task_executor(user, task)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def business_plan_document(request, document_id):
    document = BusinessPlanDocument.objects.filter(id=document_id).first()
    if document is None:
        raise Http404
    is_group = document.beneficiary_type == BusinessPlanDocument.BeneficiaryType.GROUP
    beneficiary = _beneficiary(document.beneficiary_id, is_group)
    if beneficiary is None or beneficiary.benefit_plan_id != document.benefit_plan_id:
        raise Http404
    try:
        _require_benefit_plan_access(request.user, document.benefit_plan_id)
    except PermissionDenied:
        raise Http404
    if not can_access_beneficiary(request.user, beneficiary):
        raise Http404
    if not _may_open_document(request.user, document, beneficiary):
        raise Http404

    try:
        handle = document.file.open("rb")
    except (FileNotFoundError, OSError):
        logger.error("Business plan document %s is missing from storage", document.id)
        raise Http404
    response = FileResponse(
        handle,
        content_type=document.content_type,
        as_attachment=document.content_type != PDF_CONTENT_TYPE,
        filename=document.original_filename,
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    logger.info("Business plan document %s opened by user %s", document.id, request.user.id)
    return response
