from fastapi import APIRouter, Depends
from sqlalchemy import text
from backend.api.knowledge_routes import factory, get_current_user
from backend.health.service import timeline, correct

router = APIRouter(prefix="/api/health-records")


@router.get("")
def records(user=Depends(get_current_user)):
    with factory()() as db:
        uid = user["user_id"]
        return dict(
            metrics=timeline(db, uid),
            cloud=db.scalar(
                text("SELECT cloud_reports FROM users WHERE user_id=:u"), dict(u=uid)
            ),
        )


@router.put("/cloud")
def cloud(enabled: bool, user=Depends(get_current_user)):
    with factory().begin() as db:
        db.execute(
            text("UPDATE users SET cloud_reports=:e WHERE user_id=:u"),
            dict(e=enabled, u=user["user_id"]),
        )


from pydantic import BaseModel


class Correction(BaseModel):
    metric: int
    revision: int
    value: str


@router.post("/{fid}")
def change(fid: str, payload: Correction, user=Depends(get_current_user)):
    with factory().begin() as db:
        correct(
            db, user["user_id"], fid, payload.metric, payload.revision, payload.value
        )
