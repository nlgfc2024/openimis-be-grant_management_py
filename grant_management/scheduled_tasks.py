import logging

from apscheduler.triggers.cron import CronTrigger

from grant_management.document_cleanup import remove_unused_business_plan_documents

logger = logging.getLogger(__name__)


def schedule_tasks(scheduler):
    scheduler.add_job(
        remove_unused_business_plan_documents,
        trigger=CronTrigger(hour=2, minute=30),
        id="grant_management_business_plan_document_cleanup",
        max_instances=1,
        replace_existing=True,
    )
    logger.info("Scheduled the daily business plan document cleanup")
