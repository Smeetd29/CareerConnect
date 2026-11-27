"""Per-endpoint throttles for expensive (LLM / ML / email) or abusable endpoints.

Rates live in settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES'] and can be tuned
via env vars without code changes.
"""
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle


class SummarizeThrottle(UserRateThrottle):
    scope = 'ai_summarize'


class AutofillThrottle(UserRateThrottle):
    scope = 'ai_autofill'


class RecommendationsThrottle(UserRateThrottle):
    scope = 'ai_recommendations'


class AgentTriggerThrottle(UserRateThrottle):
    """Manual agent triggers: run-now, send-now (emails), scheduling propose (emails)."""
    scope = 'agent_trigger'


class ResumeUploadThrottle(UserRateThrottle):
    """Counts only requests that actually carry a file upload."""
    scope = 'resume_upload'

    def allow_request(self, request, view):
        if not request.FILES:
            return True
        return super().allow_request(request, view)


class BookingLinkThrottle(AnonRateThrottle):
    """Public magic-link endpoints (per client IP)."""
    scope = 'booking_link'
