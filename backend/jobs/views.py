from django.db import models
from django.utils import timezone

from rest_framework import filters, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import Job, SavedJob
from .serializers import JobSerializer, SavedJobSerializer

from users.permissions import IsCandidate, IsJobOwner, IsRecruiter

def _csv_param(request, name):
    raw = request.query_params.get(name) or ''
    return [v.strip() for v in raw.split(',') if v.strip()]


class JobViewSet(viewsets.ModelViewSet):
    queryset = Job.objects.all()
    serializer_class = JobSerializer
    throttle_scope = 'burst'
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['title', 'description', 'category']
    ordering_fields = ['created_at', 'pay_amount']

    def get_permissions(self):
        if self.action == 'create':
            return [IsRecruiter()]
        if self.action in ['update', 'partial_update', 'destroy']:
            return [IsRecruiter(), IsJobOwner()]
        return [permissions.AllowAny()]

    def perform_create(self, serializer):
        serializer.save(recruiter=self.request.user)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return Response(
            {'message': 'Job deleted successfully'},
            status=status.HTTP_200_OK
        )

    def get_queryset(self):
        now = timezone.now()
        manage = self.request.query_params.get('manage')

        # select_related + the is_saved subquery keep this to one query however many jobs there are
        # (it used to run three extra queries per job: recruiter, recruiter profile, saved?).
        base_qs = Job.objects.select_related('recruiter__recruiter_profile').annotate(
            applications_count=models.Count(
                'applications',
                filter=models.Q(applications__archived_at__isnull=True),
            )
        )
        user = self.request.user
        if user.is_authenticated:
            base_qs = base_qs.annotate(
                is_saved_flag=models.Exists(
                    SavedJob.objects.filter(job=models.OuterRef('pk'), user=user)
                )
            )

        if manage and self.request.user.is_authenticated and self.request.user.is_recruiter:
            return base_qs.filter(recruiter=self.request.user).order_by('-created_at')

        queryset = base_qs.filter(is_active=True)
        queryset = queryset.filter(models.Q(expires_at__gt=now) | models.Q(expires_at__isnull=True))

        category = self.request.query_params.get('category')
        job_type = self.request.query_params.get('job_type')
        location_type = self.request.query_params.get('location_type')
        min_pay = self.request.query_params.get('min_pay')

        if category:
            queryset = queryset.filter(category__iexact=category)
        # job_type and location_type accept one value or a comma-separated list.
        if job_type:
            queryset = queryset.filter(job_type__in=_csv_param(self.request, 'job_type'))
        if location_type:
            queryset = queryset.filter(location_type__in=_csv_param(self.request, 'location_type'))
        if min_pay:
            try:
                queryset = queryset.filter(pay_amount__gte=float(min_pay))
            except ValueError:
                pass

        return queryset.order_by('-created_at')

    @action(detail=False, methods=['get'])
    def categories(self, request):
        """Categories of open jobs, most jobs first (for the candidate filter)."""
        now = timezone.now()
        rows = (
            Job.objects.filter(is_active=True)
            .filter(models.Q(expires_at__gt=now) | models.Q(expires_at__isnull=True))
            .values('category').annotate(count=models.Count('id')).order_by('-count', 'category')
        )
        return Response([{'name': r['category'], 'count': r['count']} for r in rows if r['category']])

class SavedJobViewSet(viewsets.ModelViewSet):
    serializer_class = SavedJobSerializer
    permission_classes = [IsCandidate]

    def get_queryset(self):
        # One prefetch fills recruiter, profile, applicant count and is_saved for every saved job.
        jobs = Job.objects.select_related('recruiter__recruiter_profile').annotate(
            applications_count=models.Count(
                'applications', filter=models.Q(applications__archived_at__isnull=True),
            ),
            is_saved_flag=models.Value(True, output_field=models.BooleanField()),
        )
        return SavedJob.objects.filter(user=self.request.user).prefetch_related(models.Prefetch('job', queryset=jobs))

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)
