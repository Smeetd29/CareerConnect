from rest_framework.authentication import SessionAuthentication


class SessionAuthentication401(SessionAuthentication):
    """Session auth that answers unauthenticated requests with 401 (not 403).

    DRF only returns 401 when the first authenticator supplies a
    WWW-Authenticate challenge. Plain SessionAuthentication has none, so
    without BasicAuthentication every anonymous request would become 403 and
    the frontend's 401 -> "auth:unauthorized" logout handler would stop firing.
    The custom scheme name ensures browsers never pop a Basic-auth dialog.
    """

    def authenticate_header(self, request):
        return 'Session'
