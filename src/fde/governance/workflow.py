"""G3: Request workflow — state machine for waiver lifecycle."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional


class WaiverState(str, Enum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"
    REJECTED = "rejected"


# Valid transitions only
ALLOWED_TRANSITIONS: dict[WaiverState, set[WaiverState]] = {
    WaiverState.DRAFT: {WaiverState.PENDING_REVIEW},
    WaiverState.PENDING_REVIEW: {WaiverState.APPROVED, WaiverState.REJECTED},
    WaiverState.APPROVED: {WaiverState.ACTIVE},
    WaiverState.ACTIVE: {WaiverState.EXPIRED, WaiverState.REVOKED},
    WaiverState.EXPIRED: set(),   # terminal
    WaiverState.REVOKED: set(),   # terminal
    WaiverState.REJECTED: set(),  # terminal
}


class WorkflowError(Exception):
    pass


@dataclass
class StateTransition:
    from_state: WaiverState
    to_state: WaiverState
    actor: str
    timestamp: str
    reason: Optional[str] = None


@dataclass
class WaiverWorkflow:
    waiver_id: str
    current_state: WaiverState = WaiverState.DRAFT
    transitions: list[StateTransition] = field(default_factory=list)

    def transition(
        self, to_state: WaiverState, actor: str,
        reason: Optional[str] = None,
    ) -> None:
        """Move to new state. Raises if transition is illegal."""
        if to_state not in ALLOWED_TRANSITIONS[self.current_state]:
            raise WorkflowError(
                f"Illegal transition: {self.current_state.value} → {to_state.value}. "
                f"Allowed from {self.current_state.value}: "
                f"{[s.value for s in ALLOWED_TRANSITIONS[self.current_state]]}"
            )
        self.transitions.append(StateTransition(
            from_state=self.current_state,
            to_state=to_state,
            actor=actor.strip(),
            timestamp=datetime.now(timezone.utc).isoformat(),
            reason=reason,
        ))
        self.current_state = to_state

    def is_terminal(self) -> bool:
        return len(ALLOWED_TRANSITIONS[self.current_state]) == 0
