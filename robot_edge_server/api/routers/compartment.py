"""Compartment unlock REST endpoint."""
import logging

from fastapi import APIRouter, HTTPException

from ros_adapter.actions import unlock_compartment

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/compartment", tags=["compartment"])


@router.post("/unlock")
async def unlock():
    ok = await unlock_compartment()
    if not ok:
        raise HTTPException(status_code=503, detail="Compartment publisher not available")

    # Advance SM: determine which cabinet trigger applies based on current phase
    from services.mission_sm import mission, MissionPhase, InvalidTransitionError

    phase_trigger_map = {
        MissionPhase.AT_PICKUP:      "cabinet_opened_pickup",
        MissionPhase.AT_DESTINATION: "cabinet_opened_dest",
    }
    trigger = phase_trigger_map.get(mission.phase)
    if trigger and mission.can_transition(trigger):
        try:
            mission.transition(trigger, actor="system:compartment")
        except InvalidTransitionError as e:
            logger.warning(f"SM transition skipped on unlock: {e}")
    else:
        logger.debug(
            f"Compartment unlocked but no SM transition for phase '{mission.phase.value}'"
        )

    return {"unlocked": True}


@router.post("/confirm-load")
async def confirm_load():
    """Staff confirms item has been placed in compartment at pickup location."""
    from services.mission_sm import mission, InvalidTransitionError

    if not mission.can_transition("load_confirmed"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot confirm load from phase '{mission.phase.value}'"
        )
    try:
        mission.transition("load_confirmed", actor="system:staff")
    except InvalidTransitionError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"confirmed": True}
