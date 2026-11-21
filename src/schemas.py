"""schemas.py - Pydantic models: the shape of every piece of data passed between stages.
If data doesn't match the shape, Pydantic raises an error BEFORE the AI or the database sees it."""
from typing import List, Literal, Optional
from pydantic import BaseModel, Field, field_validator

Decision = Literal["CLEAR", "HOLD_FOR_CONFIRMATION", "ESCALATE"]
PaymentState = Literal["RECEIVED", "CLEARED", "PENDING_CONFIRMATION", "ESCALATED", "CANCELLED", "REVERSED"]


class PaymentRequest(BaseModel):
    """A flagged payment + the message that came with it (stage 1: trigger)."""
    txn_id: str = Field(min_length=1, max_length=40)
    sender: str = Field(min_length=1, max_length=40)
    recipient: Optional[str] = Field(default=None, max_length=40)   # may be missing!
    amount_aed: float = Field(gt=0, le=100_000)
    message: str = Field(default="", max_length=5000)
    created_at: Optional[str] = None          # ISO time; None = unknown
    ticket_image: Optional[str] = None        # file name in data/tickets

    @field_validator("recipient")
    @classmethod
    def clean_handle(cls, v):
        if v is None:
            return None
        v = v.strip()
        return v or None


class AIAssessment(BaseModel):
    """What the LLM must return. It describes risk; it does NOT pick the route."""
    risk_level: Literal["low", "medium", "high"]
    confidence: float = Field(ge=0, le=1)
    scam_type: str = Field(default="none", max_length=60)
    signals: List[str] = Field(default_factory=list, max_length=10)
    unclear_terms: List[str] = Field(default_factory=list, max_length=10)
    explanation_for_student: str = Field(max_length=600)
    # Round 3: 1-3 short, practical tips for the student (shown under the AI's explanation). Advice only.
    safety_tips: List[str] = Field(default_factory=list, max_length=3)

    @field_validator("safety_tips")
    @classmethod
    def short_tips(cls, v):
        return [str(t).strip()[:160] for t in v if str(t).strip()][:3]


class StateChange(BaseModel):
    case_id: int
    new_state: PaymentState
    actor: Literal["agent", "student", "staff"]
    reason: str = Field(max_length=500)
