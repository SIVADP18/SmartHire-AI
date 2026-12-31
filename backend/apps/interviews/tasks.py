from datetime import timedelta
import logging

from celery import shared_task
from django.utils import timezone

from .models import Interview, Notification, TaskStatus
from .notification_service import create_notification
from .transcription_service import run_transcription_task
from .video_analysis_service import run_video_analysis_task

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=2)
def send_upcoming_interview_reminders(self, window_hours=24):
    """Send idempotent reminders for scheduled upcoming interviews (excludes completed/abandoned)."""
    now = timezone.now()
    window_end = now + timedelta(hours=window_hours)
    upcoming = Interview.objects.select_related("candidate").filter(
        status__in=[Interview.Status.CREATED, Interview.Status.PAUSED],
        scheduled_at__isnull=False,
        scheduled_at__gte=now,
        scheduled_at__lte=window_end,
    )
    sent_count = 0
    for interview in upcoming:
        try:
            scheduled_utc = timezone.localtime(interview.scheduled_at).strftime("%Y-%m-%d %H:%M %Z")
            before_exists = Notification.objects.filter(
                recipient=interview.candidate,
                interview=interview,
                category=Notification.Category.INTERVIEW,
                title__startswith="Upcoming interview reminder:",
            ).exists()
            note = create_notification(
                recipient=interview.candidate,
                interview=interview,
                category=Notification.Category.INTERVIEW,
                title=f"Upcoming interview reminder: {interview.target_role}",
                message=(
                    f"You have a scheduled {interview.get_interview_type_display()} mock interview "
                    f"for {interview.target_role} at {scheduled_utc}."
                ),
                deduplicate=True,
                dedup_key="Upcoming interview reminder:",
                is_reminder=True,
            )
            if getattr(note, "_was_created", not before_exists):
                sent_count += 1
        except Exception:
            logger.exception("Failed upcoming interview reminder for interview %s", interview.pk)
    return {"reminders_created": sent_count}


@shared_task(bind=True, max_retries=2)
def send_pending_assessment_reminders(self, stale_minutes=15):
    """Send idempotent reminders for completed interviews whose assessment is still pending."""
    now = timezone.now()
    cutoff = now - timedelta(minutes=stale_minutes)
    candidates = Interview.objects.select_related("candidate", "assessment").filter(
        status=Interview.Status.COMPLETED,
        completed_at__isnull=False,
        completed_at__lte=cutoff,
    )
    sent_count = 0
    for interview in candidates:
        assessment = getattr(interview, "assessment", None)
        has_active_or_failed = interview.background_tasks.filter(
            status__in=[
                TaskStatus.State.PENDING,
                TaskStatus.State.PROCESSING,
                TaskStatus.State.FAILED,
            ]
        ).exists()
        if assessment is not None and assessment.overall_score is not None and not has_active_or_failed:
            continue
        try:
            before_exists = Notification.objects.filter(
                recipient=interview.candidate,
                interview=interview,
                category=Notification.Category.ASSESSMENT,
                title__startswith="Pending assessment reminder:",
            ).exists()
            note = create_notification(
                recipient=interview.candidate,
                interview=interview,
                category=Notification.Category.ASSESSMENT,
                title=f"Pending assessment reminder: {interview.target_role}",
                message=(
                    "Your interview assessment is still pending or partially analyzed. "
                    "Open your session review to check background task status."
                ),
                deduplicate=True,
                dedup_key="Pending assessment reminder:",
                is_reminder=True,
            )
            if getattr(note, "_was_created", not before_exists):
                sent_count += 1
        except Exception:
            logger.exception("Failed pending assessment reminder for interview %s", interview.pk)
    return {"reminders_created": sent_count}


__all__ = (
    "run_transcription_task",
    "run_video_analysis_task",
    "send_upcoming_interview_reminders",
    "send_pending_assessment_reminders",
)
