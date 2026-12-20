from celery import shared_task


@shared_task(name="application.tasks.send_application_email")
def send_application_email_task(application_id: int, kind: str) -> bool:
    # No automatic retry: a retry after a half-finished SMTP send could email the candidate twice.
    from application.emails import send_application_email

    return send_application_email(application_id, kind)
