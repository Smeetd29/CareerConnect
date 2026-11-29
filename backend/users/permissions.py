"""Shared DRF role permissions (single source of truth for every app)."""
from rest_framework import permissions


class IsRecruiter(permissions.BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_recruiter)


class IsCandidate(permissions.BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_candidate)


class IsJobOwner(IsRecruiter):
    """Recruiter who owns the Job object being accessed."""

    def has_object_permission(self, request, view, obj):
        return obj.recruiter_id == request.user.id
