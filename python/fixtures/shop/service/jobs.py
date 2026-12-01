from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.orm import Session

from service.db import list_items

scheduler = BackgroundScheduler()


def count_stock(session: Session) -> int:
    return len(list_items(session))


def start() -> None:
    scheduler.add_job(count_stock, "interval", minutes=5)
    scheduler.start()
