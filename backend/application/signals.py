from __future__ import annotations

import logging
from functools import partial
from django.db import transaction
from django.db.models.signals import post_save, post_delete, pre_save
from django.dispatch import receiver
from application.models import Application
from jobs.models import Job
from users.models import CandidateProfile
from application.ai.recommendations import invalidate_recommendation_cache

logger = logging.getLogger(__name__)

@receiver(post_save, sender=CandidateProfile)
def on_candidate_profile_updated(sender, instance, **kwargs):
    logger.debug("CandidateProfile updated for user %s, invalidating recommendations cache", instance.user_id)
    transaction.on_commit(partial(invalidate_recommendation_cache, instance.user_id))

@receiver([post_save, post_delete], sender=Job)
def on_job_changed(sender, instance, **kwargs):
    logger.debug("Job %s changed, invalidating global recommendation cache and scheduling FAISS update", instance.id)
    from application.ai.tasks import rebuild_faiss_index_task
    transaction.on_commit(invalidate_recommendation_cache)
    transaction.on_commit(rebuild_faiss_index_task.delay, robust=True)

@receiver(pre_save, sender=Application)
def remember_previous_status(sender, instance, **kwargs):
    instance._previous_status = (
        Application.objects.filter(pk=instance.pk).values_list("status", flat=True).first() if instance.pk else None
    )


@receiver(post_save, sender=Application)
def on_application_created(sender, instance, created, **kwargs):
    if created:
        logger.debug("Application created for candidate %s on job %s, invalidating cache", instance.candidate_id, instance.job_id)
        transaction.on_commit(partial(invalidate_recommendation_cache, instance.candidate_id))


@receiver(post_save, sender=Application)
def email_candidate_on_status_change(sender, instance, created, **kwargs):
    """Shortlisted / rejected / accepted emails, and "received" when an Auto-Apply draft is submitted.
    (A normal Apply sends "received" from ApplicationViewSet.perform_create.)"""
    if created:
        return
    from application.emails import RECEIVED, STATUS_EMAILS, queue_application_email

    previous = getattr(instance, "_previous_status", None)
    if previous == instance.status:
        return
    if instance.status in STATUS_EMAILS:
        queue_application_email(instance.pk, instance.status)
    elif previous == "DRAFT" and instance.status == "PENDING":
        queue_application_email(instance.pk, RECEIVED)
