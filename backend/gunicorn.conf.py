import logging


preload_app = True


def on_starting(server):
    from django.conf import settings

    from application.ai.pipeline import import_model_libraries

    if settings.AI_PRELOAD_MODELS:
        try:
            import_model_libraries()
        except Exception:
            logging.getLogger(__name__).exception("Unable to import the model libraries in the Gunicorn master")


def post_worker_init(worker):
    from application.ai.pipeline import start_model_preload

    start_model_preload()
