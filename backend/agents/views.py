from __future__ import annotations

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle
from rest_framework.views import APIView

from agents.graph import execute_digest_agent, execute_scheduling_agent
from agents.guardrails import is_agent_enabled
from agents.models import (
    AgentAction,
    AgentRun,
    AutoApplySettings,
    DigestSubscription,
    InterviewSlotProposal,
    ScreeningAgentSettings,
)
from agents.tasks import run_manual_auto_apply
from agents.tools import book_interview, is_proposal_expired
from application.models import Application
from job.throttles import AgentTriggerThrottle, BookingLinkThrottle
from users.models import User

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Input validation for agent settings (previously raw int() on request.data:
# non-numeric input crashed with 500 and values were unbounded).
# ---------------------------------------------------------------------------
class AutoApplySettingsInput(serializers.Serializer):
    enabled = serializers.BooleanField(required=False)
    min_score_threshold = serializers.IntegerField(required=False, min_value=0, max_value=100)
    mode = serializers.ChoiceField(required=False, choices=["review_first", "auto_submit"])
    daily_cap = serializers.IntegerField(required=False, min_value=1, max_value=20)
    excluded_companies = serializers.ListField(
        required=False, max_length=100,
        child=serializers.CharField(max_length=200, allow_blank=False, trim_whitespace=True),
    )


class DigestSettingsInput(serializers.Serializer):
    frequency = serializers.ChoiceField(required=False, choices=["daily", "weekly", "off"])
    min_score_threshold = serializers.IntegerField(required=False, min_value=0, max_value=100)
    max_jobs_per_digest = serializers.IntegerField(required=False, min_value=1, max_value=50)


class ScreeningSettingsInput(serializers.Serializer):
    enabled = serializers.BooleanField(required=False)
    shortlist_threshold = serializers.IntegerField(required=False, min_value=0, max_value=100)
    reject_threshold = serializers.IntegerField(required=False, min_value=0, max_value=100)
    auto_execute_extreme_scores = serializers.BooleanField(required=False)


def _apply_settings(instance, input_cls, data):
    """Validate `data` with `input_cls` and copy the supplied fields onto `instance`.

    Returns a 400 Response on invalid input, else None.
    """
    ser = input_cls(data=data)
    if not ser.is_valid():
        return Response(ser.errors, status=status.HTTP_400_BAD_REQUEST)
    for field, value in ser.validated_data.items():
        setattr(instance, field, value)
    return None


class AutoApplySettingsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        settings, _ = AutoApplySettings.objects.get_or_create(user=request.user)
        return Response({
            "enabled": settings.enabled,
            "min_score_threshold": settings.min_score_threshold,
            "mode": settings.mode,
            "daily_cap": settings.daily_cap,
            "excluded_companies": settings.excluded_companies,
        })

    def put(self, request):
        settings, _ = AutoApplySettings.objects.get_or_create(user=request.user)
        error = _apply_settings(settings, AutoApplySettingsInput, request.data)
        if error:
            return error
        settings.save()
        return Response({
            "enabled": settings.enabled,
            "min_score_threshold": settings.min_score_threshold,
            "mode": settings.mode,
            "daily_cap": settings.daily_cap,
            "excluded_companies": settings.excluded_companies,
        })

class AutoApplyPendingView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        actions = (
            AgentAction.objects.filter(
                user=request.user,
                agent_type="auto_apply",
                status="pending",
            )
            .select_related("job")
            .order_by("-created_at")
        )
        data = []
        for a in actions:
            data.append({
                "action_id": a.id,
                "application_id": a.object_id,
                "job_id": a.job_id,
                "job_title": a.job.title if a.job else "",
                "company_name": a.job.company_name if a.job else "",
                "score": a.payload.get("score"),
                "cover_letter": a.payload.get("cover_letter"),
                "created_at": a.created_at,
            })
        return Response(data)

JOB_CLOSED_MESSAGE = "This job is no longer accepting applications. You can discard this draft."


def _job_closed(job):
    return not job.is_active or bool(job.expires_at and job.expires_at <= timezone.now())


class AutoApplyApproveView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, action_id: int):
        action = AgentAction.objects.filter(
            id=action_id,
            user=request.user,
            agent_type="auto_apply",
        ).first()
        if not action:
            return Response({"error": "Action not found"}, status=status.HTTP_404_NOT_FOUND)
        if action.status != "pending":
            return Response({"error": f"Action is already {action.status}"}, status=status.HTTP_400_BAD_REQUEST)
        app = Application.objects.filter(id=action.object_id, candidate=request.user).select_related("job").first()
        if app and _job_closed(app.job):
            return Response({"error": JOB_CLOSED_MESSAGE}, status=status.HTTP_400_BAD_REQUEST)
        if app:
            app.status = "PENDING"
            app.save(update_fields=["status"])
        action.status = "approved"
        action.approved_by = request.user
        action.approved_at = timezone.now()
        action.executed = True
        action.save()
        return Response({"message": "Application submitted successfully"})

class AutoApplyRejectView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, action_id: int):
        action = AgentAction.objects.filter(
            id=action_id,
            user=request.user,
            agent_type="auto_apply",
        ).first()
        if not action:
            return Response({"error": "Action not found"}, status=status.HTTP_404_NOT_FOUND)
        Application.objects.filter(id=action.object_id, candidate=request.user, status="DRAFT").delete()
        action.status = "rejected"
        action.approved_by = request.user
        action.approved_at = timezone.now()
        action.save()
        return Response({"message": "Draft application discarded"})

class AutoApplyEditAndApproveView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, action_id: int):
        action = AgentAction.objects.filter(
            id=action_id,
            user=request.user,
            agent_type="auto_apply",
        ).first()
        if not action:
            return Response({"error": "Action not found"}, status=status.HTTP_404_NOT_FOUND)
        cover_letter = request.data.get("cover_letter")
        if not cover_letter:
            return Response({"error": "Cover letter content required"}, status=status.HTTP_400_BAD_REQUEST)
        app = Application.objects.filter(id=action.object_id, candidate=request.user).select_related("job").first()
        if app and _job_closed(app.job):
            return Response({"error": JOB_CLOSED_MESSAGE}, status=status.HTTP_400_BAD_REQUEST)
        if app:
            app.cover_letter = cover_letter
            app.status = "PENDING"
            app.save(update_fields=["cover_letter", "status"])
        payload = action.payload or {}
        payload["cover_letter"] = cover_letter
        action.payload = payload
        action.status = "approved"
        action.approved_by = request.user
        action.approved_at = timezone.now()
        action.executed = True
        action.save()
        return Response({"message": "Edited application submitted successfully"})

class AutoApplyRunNowView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [UserRateThrottle, AgentTriggerThrottle]

    def post(self, request):
        if not is_agent_enabled("auto_apply"):
            return Response({"error": "Agent run failed. Please try again later."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)  # detail is logged server-side
        run_settings = getattr(request.user, "auto_apply_settings", None)
        if not run_settings or not run_settings.enabled:
            return Response({"skipped": True, "message": "Auto-apply is disabled in user settings"})
        with transaction.atomic():
            User.objects.select_for_update().get(pk=request.user.pk)
            run = AgentRun.objects.filter(
                user=request.user, agent_type="auto_apply", trigger="manual",
                status__in=["queued", "running"], started_at__gte=timezone.now() - AUTO_APPLY_RUN_TIMEOUT,
            ).first()
            if run is None:
                run = AgentRun.objects.create(user=request.user, agent_type="auto_apply", trigger="manual", status="queued")
                transaction.on_commit(lambda: self.enqueue(run.pk))
        return Response({"run_id": run.pk}, status=status.HTTP_202_ACCEPTED)

    @staticmethod
    def enqueue(run_id):
        try:
            run_manual_auto_apply.apply_async(args=[run_id], retry=False, expires=600)
        except Exception:
            logger.exception("Unable to queue auto-apply run %s", run_id)
            AgentRun.objects.filter(pk=run_id, status="queued").update(status="failed", completed_at=timezone.now())


AUTO_APPLY_RUN_TIMEOUT = timedelta(minutes=15)


class AutoApplyRunStatusView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, run_id):
        run = AgentRun.objects.filter(pk=run_id, user=request.user, agent_type="auto_apply", trigger="manual").first()
        if run is None:
            return Response({"error": "Auto-apply run not found."}, status=status.HTTP_404_NOT_FOUND)
        run_status = run.status
        if run_status in ("queued", "running") and timezone.now() - run.started_at > AUTO_APPLY_RUN_TIMEOUT:
            run_status = "failed"
        data = {"status": run_status}
        if run_status == "completed":
            count = run.actions.count()
            data.update(message=f"Auto-apply scan complete. {count} applications processed.", action_count=count)
        elif run_status == "failed":
            data["error"] = "Agent run failed. Please try again later."
        return Response(data)

class DigestSettingsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        sub, _ = DigestSubscription.objects.get_or_create(user=request.user)
        return Response({
            "frequency": sub.frequency,
            "min_score_threshold": sub.min_score_threshold,
            "max_jobs_per_digest": sub.max_jobs_per_digest,
            "last_sent_at": sub.last_sent_at,
        })

    def put(self, request):
        sub, _ = DigestSubscription.objects.get_or_create(user=request.user)
        error = _apply_settings(sub, DigestSettingsInput, request.data)
        if error:
            return error
        sub.save()
        return Response({
            "frequency": sub.frequency,
            "min_score_threshold": sub.min_score_threshold,
            "max_jobs_per_digest": sub.max_jobs_per_digest,
            "last_sent_at": sub.last_sent_at,
        })

class DigestSendNowView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [UserRateThrottle, AgentTriggerThrottle]

    def post(self, request):
        result = execute_digest_agent(user_id=request.user.id, trigger="manual")
        if "error" in result:
            return Response({"error": "Agent run failed. Please try again later."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)  # detail is logged server-side
        if "skipped" in result:
            return Response({"message": result["skipped"]}, status=status.HTTP_200_OK)
        rec_jobs = result.get("recommended_jobs", [])
        return Response({
            "message": f"Digest generated and sent with {len(rec_jobs)} job matches.",
            "recommended_count": len(rec_jobs),
        })

class SchedulingProposeView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [UserRateThrottle, AgentTriggerThrottle]

    def post(self, request):
        application_id = request.data.get("application_id")
        if not application_id:
            return Response({"error": "application_id is required"}, status=status.HTTP_400_BAD_REQUEST)
        app = Application.objects.filter(id=application_id, job__recruiter=request.user).first()
        if not app:
            return Response({"error": "Application not found or unauthorized"}, status=status.HTTP_404_NOT_FOUND)
        result = execute_scheduling_agent(application_id=app.id, trigger="manual")
        if "error" in result:
            return Response({"error": "Agent run failed. Please try again later."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)  # detail is logged server-side
        return Response({
            "message": "Interview slots proposed and invitation email sent to candidate",
            "proposal_id": result.get("proposal_id"),
        })

class SchedulingSlotDetailView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [AnonRateThrottle, BookingLinkThrottle]

    def get(self, request, magic_token: str):
        proposal = (
            InterviewSlotProposal.objects.filter(magic_token=magic_token)
            .select_related("application__job", "application__candidate")
            .first()
        )
        if not proposal or is_proposal_expired(proposal):
            # Same response for unknown and expired tokens: don't disclose candidate/job details.
            return Response({"error": "Invalid or expired interview link"}, status=status.HTTP_404_NOT_FOUND)
        app = proposal.application
        return Response({
            "proposal_id": proposal.id,
            "status": proposal.status,
            "candidate_name": app.full_name,
            "job_title": app.job.title,
            "company_name": app.job.company_name,
            "proposed_slots": proposal.proposed_slots,
            "created_at": proposal.created_at,
        })

class SchedulingConfirmView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [AnonRateThrottle, BookingLinkThrottle]

    def post(self, request, magic_token: str):
        chosen_slot = request.data.get("chosen_slot")
        if not chosen_slot:
            return Response({"error": "chosen_slot (ISO datetime string) is required"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            with transaction.atomic():
                # Row lock: two concurrent confirms on the same link can't both book.
                proposal = (
                    InterviewSlotProposal.objects.select_for_update()
                    .filter(magic_token=magic_token)
                    .select_related("application__job", "application__candidate")
                    .first()
                )
                if not proposal:
                    return Response({"error": "Invalid or expired interview link"}, status=status.HTTP_404_NOT_FOUND)
                interview = book_interview(proposal, chosen_slot)
            return Response({
                "message": "Interview booked successfully",
                "scheduled_at": interview.scheduled_at,
                "meeting_link": interview.meeting_link,
            })
        except ValueError as ve:
            # ValueErrors from book_interview are user-facing validation messages.
            return Response({"error": str(ve)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.exception("Interview booking failed for token %s…", magic_token[:6])
            return Response({"error": "Booking failed. Please try again later."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

class ScreeningQueueView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        actions = (
            AgentAction.objects.filter(
                agent_type="screening",
                status="pending",
                job__recruiter=request.user,
            )
            .select_related("user", "job")
            .order_by("-created_at")
        )
        data = []
        for a in actions:
            data.append({
                "action_id": a.id,
                "application_id": a.object_id,
                "candidate_name": a.user.get_full_name() or a.user.username if a.user else "Unknown",
                "candidate_email": a.user.email if a.user else "",
                "job_id": a.job_id,
                "job_title": a.job.title if a.job else "",
                "score": a.payload.get("score"),
                "proposed_decision": a.payload.get("decision"),
                "rationale": a.payload.get("rationale"),
                "created_at": a.created_at,
            })
        return Response(data)

class ScreeningApproveView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, action_id: int):
        action = AgentAction.objects.filter(
            id=action_id,
            agent_type="screening",
            job__recruiter=request.user,
        ).first()
        if not action:
            return Response({"error": "Action not found or unauthorized"}, status=status.HTTP_404_NOT_FOUND)
        if action.status != "pending":
            return Response({"error": f"Action is already {action.status}"}, status=status.HTTP_400_BAD_REQUEST)
        proposed_decision = action.payload.get("decision")
        application = Application.objects.filter(id=action.object_id).first()
        if application:
            if proposed_decision == "shortlist":
                application.status = "SHORTLISTED"
            elif proposed_decision == "reject":
                application.status = "REJECTED"
            application.save(update_fields=["status"])
        action.status = "approved"
        action.approved_by = request.user
        action.approved_at = timezone.now()
        action.executed = True
        action.save()
        return Response({"message": f"Screening decision '{proposed_decision}' approved successfully"})

class ScreeningOverrideView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, action_id: int):
        action = AgentAction.objects.filter(
            id=action_id,
            agent_type="screening",
            job__recruiter=request.user,
        ).first()
        if not action:
            return Response({"error": "Action not found or unauthorized"}, status=status.HTTP_404_NOT_FOUND)
        override_decision = request.data.get("decision")
        if override_decision not in ("shortlist", "reject"):
            return Response({"error": "Decision must be 'shortlist' or 'reject'"}, status=status.HTTP_400_BAD_REQUEST)
        application = Application.objects.filter(id=action.object_id).first()
        if application:
            application.status = "SHORTLISTED" if override_decision == "shortlist" else "REJECTED"
            application.save(update_fields=["status"])
        payload = action.payload or {}
        payload["override_decision"] = override_decision
        action.payload = payload
        action.status = "approved"
        action.approved_by = request.user
        action.approved_at = timezone.now()
        action.executed = True
        action.save()
        return Response({"message": f"Screening decision overridden to '{override_decision}'"})

class ScreeningSettingsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        settings, _ = ScreeningAgentSettings.objects.get_or_create(recruiter=request.user)
        return Response({
            "enabled": settings.enabled,
            "shortlist_threshold": settings.shortlist_threshold,
            "reject_threshold": settings.reject_threshold,
            "auto_execute_extreme_scores": settings.auto_execute_extreme_scores,
        })

    def put(self, request):
        settings, _ = ScreeningAgentSettings.objects.get_or_create(recruiter=request.user)
        error = _apply_settings(settings, ScreeningSettingsInput, request.data)
        if error:
            return error
        if settings.reject_threshold >= settings.shortlist_threshold:
            return Response(
                {"reject_threshold": ["Must be lower than shortlist_threshold."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        settings.save()
        return Response({
            "enabled": settings.enabled,
            "shortlist_threshold": settings.shortlist_threshold,
            "reject_threshold": settings.reject_threshold,
            "auto_execute_extreme_scores": settings.auto_execute_extreme_scores,
        })
