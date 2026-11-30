from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter, ValidationError


class ExpressionAction(BaseModel):
    action_type: Literal["expression"]
    mood: Literal["neutral", "happy", "warm", "empathetic", "curious", "thoughtful", "sad"]
    intensity: float = Field(ge=0.0, le=1.0)
    duration_ms: int = Field(ge=100, le=10000)


class LookAtAction(BaseModel):
    action_type: Literal["look_at"]
    target: Literal["camera", "user", "object"]
    object_id: str | None = Field(default=None, max_length=64)


class AnimationAction(BaseModel):
    action_type: Literal["animation"]
    clip: Literal["idle", "nod", "head_shake", "wave", "thinking"]
    loop: bool = False


class FocusObjectAction(BaseModel):
    action_type: Literal["focus_object"]
    object_id: str = Field(min_length=1, max_length=64)


AllowlistedAction = Annotated[
    ExpressionAction | LookAtAction | AnimationAction | FocusObjectAction,
    Field(discriminator="action_type"),
]

_ACTION_ADAPTER = TypeAdapter(AllowlistedAction)


class RejectedActionRecord(BaseModel):
    raw_action: dict[str, Any]
    action_type: str
    reason: str


def validate_and_filter_actions(
    raw_actions: list[dict[str, Any]],
) -> tuple[list[ExpressionAction | LookAtAction | AnimationAction | FocusObjectAction], list[RejectedActionRecord]]:
    """Validate raw action dicts against the strict allowlisted Pydantic v2 union."""
    accepted: list[ExpressionAction | LookAtAction | AnimationAction | FocusObjectAction] = []
    rejected: list[RejectedActionRecord] = []

    for item in raw_actions:
        if not isinstance(item, dict):
            rejected.append(
                RejectedActionRecord(
                    raw_action={"value": str(item)},
                    action_type="unknown",
                    reason="Action item must be a JSON object",
                )
            )
            continue
        action_type = str(item.get("action_type", "unknown"))
        try:
            validated = _ACTION_ADAPTER.validate_python(item)
            accepted.append(validated)
        except ValidationError as exc:
            rejected.append(
                RejectedActionRecord(
                    raw_action=item,
                    action_type=action_type,
                    reason=exc.errors()[0].get("msg", "Invalid action payload"),
                )
            )

    return accepted, rejected
