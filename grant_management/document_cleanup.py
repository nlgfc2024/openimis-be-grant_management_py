"""Remove business plan documents that nothing uses.

An upload stores its file and ``BusinessPlanDocument`` row straight away, before the
plan is submitted, so documents that end up unused would build up in storage: a plan
uploaded and never submitted, one replaced by another upload before submission, and
one proposed in an approval that was rejected.

A document older than ``business_plan_document_retention_days`` is removed unless it
is, or once was, a beneficiary's approved document (its current ``json_ext`` or its
history), or is proposed by a waiting plan approval, from the form or in a grant
upload. Approved documents are kept for audit even after a newer plan replaces them.
"""
import datetime
import logging
from uuid import UUID

from django.db.models.fields.json import KeyTextTransform
from django.utils import timezone

from grant_management.apps import GrantManagementConfig
from grant_management.constants import BUSINESS_PLAN_DOCUMENT_KEY
from grant_management.models import BusinessPlanDocument

logger = logging.getLogger(__name__)


def remove_unused_business_plan_documents(now=None):
    """Delete the files and rows of unused documents past the retention age; returns how many."""
    cutoff = (now or timezone.now()) - datetime.timedelta(
        days=GrantManagementConfig.business_plan_document_retention_days)
    candidates = BusinessPlanDocument.objects.filter(uploaded_at__lt=cutoff)
    if not candidates.exists():
        return 0
    removed = 0
    for document in candidates.exclude(id__in=documents_in_use()).order_by("uploaded_at").iterator():
        try:
            document.file.delete(save=False)
        except OSError:
            # Keep the row, so the next run tries the file again.
            logger.warning("Could not delete the file %s of business plan document %s; will retry",
                           document.file.name, document.id, exc_info=True)
            continue
        document_id = document.id
        document.delete()
        removed += 1
        logger.info("Removed unused business plan document %s (%s) of beneficiary %s, uploaded %s",
                    document_id, document.original_filename, document.beneficiary_id, document.uploaded_at)
    logger.info("Business plan document cleanup removed %s document(s)", removed)
    return removed


def documents_in_use():
    """IDs of documents that are or were a beneficiary's, or are proposed by a waiting approval."""
    from social_protection.models import Beneficiary, GroupBeneficiary
    from tasks_management.models import Task

    from grant_management.plan_approval import BUSINESS_EVENTS, OPEN_STATUSES, task_proposals

    values = []
    for model in (Beneficiary, GroupBeneficiary):
        for manager in (model.objects, model.history):
            values += manager.filter(json_ext__has_key=BUSINESS_PLAN_DOCUMENT_KEY).annotate(
                _document_id=KeyTextTransform(BUSINESS_PLAN_DOCUMENT_KEY, "json_ext"),
            ).values_list("_document_id", flat=True)
    waiting = Task.objects.filter(is_deleted=False, status__in=OPEN_STATUSES, business_event__in=BUSINESS_EVENTS)
    for task in waiting.iterator():
        values += [proposal.get(BUSINESS_PLAN_DOCUMENT_KEY) for _, proposal in task_proposals(task)]
    return {document_id for document_id in map(_uuid, values) if document_id is not None}


def _uuid(value):
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None
