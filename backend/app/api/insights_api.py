"""Deep dive (fleet breakdown) and right-sizing."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..db import get_db
from ..insights import fleet, rightsizing
from ..models import VM, User
from ..security import require_viewer

router = APIRouter(prefix="/api", tags=["insights"])


@router.get("/insights/fleet")
def get_fleet(db: Session = Depends(get_db), _: User = Depends(require_viewer)):
    return fleet(db)


@router.get("/insights/rightsizing")
def get_rightsizing(days: int = Query(30, ge=3, le=90), db: Session = Depends(get_db), _: User = Depends(require_viewer)):
    return rightsizing(db, days)


@router.get("/vms/{vm_id}/rightsizing")
def vm_rightsizing(vm_id: int, days: int = Query(30, ge=3, le=90), db: Session = Depends(get_db),
                   _: User = Depends(require_viewer)):
    vm = db.get(VM, vm_id)
    if vm is None:
        raise HTTPException(404, "VM not found")
    r = rightsizing(db, days, vm_id)
    return {"item": r["items"][0] if r["items"] else None, "min_days": r["min_days"], "days": days,
            "powered_on": vm.power_state == "poweredOn"}
