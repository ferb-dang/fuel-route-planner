"""WSGI entry point. Also used by `runserver`."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

application = get_wsgi_application()

# Load the station and place data now so the first request is not slow.
from trips.services.warmup import warm_up  # noqa: E402  (needs Django set up)

warm_up()
