from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class JobOut(BaseModel):
    """Status of a background job. Poll GET /jobs/{id} until status is 'succeeded' or 'failed'."""
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: str
    status: str                    # queued | running | succeeded | failed
    attempts: int
    max_attempts: int
    error_code: str | None         # stable machine code; never raw provider text
    conversation_id: UUID | None
    eval_run_id: UUID | None
    user_turn_id: UUID | None      # filled when succeeded
    assistant_turn_id: UUID | None
    created_at: datetime
    finished_at: datetime | None
