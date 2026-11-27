
import os
import sys

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'job.settings')

application = get_wsgi_application()

if sys.argv[1:2] == ["runserver"]:
    from application.ai.pipeline import start_model_preload

    start_model_preload()
