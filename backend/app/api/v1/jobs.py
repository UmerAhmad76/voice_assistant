"""Job status (owner only). The client polls this after a 202."""
from uuid import UUID

from fastapi import APIRouter

from app.api.deps import CurrentUser, DbSession
from app.core.errors import NotFoundError
from app.repositories import jobs as jobs_repo
from app.schemas.jobs import JobOut

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}", response_model=JobOut)
def get_job(job_id: UUID, db: DbSession, user: CurrentUser) -> JobOut:
    job = jobs_repo.get(db, job_id, owner_id=user.id)   # not yours == does not exist
    if job is None:
        raise NotFoundError("Job not found")
    return JobOut.model_validate(job)
