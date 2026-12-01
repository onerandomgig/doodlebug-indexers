from fastapi import APIRouter
from sqlalchemy.orm import Session

from service.db import add_item, list_items

router = APIRouter(prefix="/items", tags=["items"])


@router.get("/")
def read_items(session: Session):
    """Every item in stock."""
    return list_items(session)


@router.post("/{name}")
def create_item(session: Session, name: str):
    return add_item(session, name)
