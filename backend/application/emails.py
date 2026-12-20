"""Emails to candidates about their applications.

Sent from settings.DEFAULT_FROM_EMAIL (with Gmail SMTP this must be the EMAIL_HOST_USER account).
Sending happens in a Celery task after the database commit, so a slow or failing mail server
never blocks or breaks an apply / status change; failures are logged, not raised.
"""
from __future__ import annotations

import logging
from functools import partial

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction

logger = logging.getLogger(__name__)

RECEIVED = "received"
STATUS_EMAILS = {"SHORTLISTED", "REJECTED", "ACCEPTED"}  # statuses the candidate is emailed about


def _message(application, kind: str) -> tuple[str, str]:
    job = application.job
    name = (application.full_name or "").strip() or application.candidate.username
    title, company = job.title, job.company_name
    track = f"{settings.PUBLIC_APP_URL}/applied-jobs"
    sign_off = ["", f"Track your applications: {track}", "", "- CareerConnect"]

    if kind == RECEIVED:
        subject = f"Application received: {title} at {company}"
        lines = [f"Hi {name},", "",
                 f"Thanks for applying for {title} at {company}. Your application has been received "
                 "and the recruiting team will review it.",
                 "We'll email you when its status changes."]
    elif kind == "SHORTLISTED":
        subject = f"You've been shortlisted: {title} at {company}"
        lines = [f"Hi {name},", "",
                 f"Good news! Your application for {title} at {company} has been shortlisted.",
                 "The recruiting team may contact you about the next steps, such as an interview."]
    elif kind == "ACCEPTED":
        subject = f"Congratulations! Your application for {title} was accepted"
        lines = [f"Hi {name},", "",
                 f"Congratulations! {company} has accepted your application for {title}.",
                 "The recruiting team will be in touch with the details."]
    elif kind == "REJECTED":
        subject = f"Update on your application for {title} at {company}"
        lines = [f"Hi {name},", "",
                 f"Thank you for your interest in {title} at {company}. After careful review, the team "
                 "has decided not to move forward with your application at this time.",
                 "We encourage you to keep exploring and applying for other roles on CareerConnect."]
    else:
        raise ValueError(f"Unknown application email kind: {kind}")
    return subject, "\n".join(lines + sign_off)


def send_application_email(application_id: int, kind: str) -> bool:
    """Send one email now. Returns True if the mail server accepted it."""
    from application.models import Application

    application = (Application.objects.select_related("job__recruiter__recruiter_profile", "candidate")
                   .filter(pk=application_id).first())
    if application is None:
        return False
    to = (application.email or application.candidate.email or "").strip()
    if not to:
        logger.info("Application %s has no email address; skipping %s email", application_id, kind)
        return False
    subject, body = _message(application, kind)
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [to], fail_silently=False)
    except Exception as exc:  # bad credentials, network, ...: log it, never break the caller
        logger.warning("Could not send %s email for application %s (%s: %s)",
                       kind, application_id, type(exc).__name__, exc)
        return False
    logger.info("Sent %s email for application %s", kind, application_id)
    return True


def queue_application_email(application_id: int, kind: str) -> None:
    """Send the email in the background once the current transaction commits."""
    from application.tasks import send_application_email_task

    transaction.on_commit(partial(send_application_email_task.delay, application_id, kind), robust=True)
