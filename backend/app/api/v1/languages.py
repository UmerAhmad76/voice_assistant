"""Supported languages (drives the frontend language picker and RTL layout)."""
from fastapi import APIRouter

from app.api.deps import CurrentUser, DbSession
from app.repositories import languages as languages_repo
from app.schemas.conversations import LanguageOut

router = APIRouter(prefix="/languages", tags=["languages"])


@router.get("", response_model=list[LanguageOut])
def list_languages(db: DbSession, _user: CurrentUser) -> list[LanguageOut]:
    return [LanguageOut.model_validate(r) for r in languages_repo.list_all(db)]
