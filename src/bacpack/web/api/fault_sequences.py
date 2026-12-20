"""Start and stop a point's fault sequence
(/devices/{device_id}/objects/{object_id}/fault-sequence/start and /stop).
Both only set the run flag: the device's runner reads it through the change
trigger and does the playing."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ... import fault_sequence, fault_sequence_state
from ..deps import get_session
from ._lookups import get_object_or_404
from ._serializers import object_dict

router = APIRouter()


@router.post("/devices/{device_id}/objects/{object_id}/fault-sequence/start")
def start_fault_sequence(device_id: int, object_id: int, session: Session = Depends(get_session)):
    """Begin at step 1 (a running sequence restarts there), also while the
    device is stopped: it plays once the device runs."""
    obj = get_object_or_404(session, device_id, object_id)
    if obj.fault_sequence is None:
        raise HTTPException(status_code=409, detail="no sequence saved")
    if obj.object_type not in fault_sequence.SEQUENCE_TYPES:
        raise HTTPException(status_code=409, detail="this object's type takes no sequence")
    fault_sequence_state.start(obj)
    session.commit()
    return object_dict(obj)


@router.post("/devices/{device_id}/objects/{object_id}/fault-sequence/stop")
def stop_fault_sequence(device_id: int, object_id: int, session: Session = Depends(get_session)):
    obj = get_object_or_404(session, device_id, object_id)
    if fault_sequence_state.is_running(obj):
        fault_sequence_state.stop(obj, "stopped")
        session.commit()
    return object_dict(obj)
