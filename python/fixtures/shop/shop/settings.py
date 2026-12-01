from celery.schedules import crontab

SECRET_KEY = "made-up-for-the-fixture"
ROOT_URLCONF = "shop.urls"

LOCAL_APPS = [
    "orders.apps.OrdersConfig",
    "catalog",
]
INSTALLED_APPS = [
    "django.contrib.auth",
    "rest_framework",
    *LOCAL_APPS,
]

CELERY_BEAT_SCHEDULE = {
    "expire-carts": {
        "task": "orders.tasks.expire_carts",
        "schedule": crontab(minute="*/15"),
    },
}
