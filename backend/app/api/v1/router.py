"""Versioned API surface. Each backend step adds its router here."""
from fastapi import APIRouter

from app.api.v1 import audio_turns, auth, conversations, evaluation, jobs, languages, models, mos, users

api_v1_router = APIRouter()
for module in (auth, users, languages, conversations, audio_turns, jobs, models, evaluation, mos):
    api_v1_router.include_router(module.router)
