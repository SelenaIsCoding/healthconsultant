import json
from sqlalchemy import text
from fastapi import HTTPException


def get_fact(db, user, oid):
    row = db.execute(
        text(
            "SELECT id,field,value_json AS value,source_ref,confirmed_at,revision FROM health_facts WHERE user_id=:u AND id=:id FOR SHARE"
        ),
        dict(u=user, id=oid),
    ).first()
    if not row:
        raise HTTPException(404)
    return dict(row._mapping)


def save(db, user, payload, key):
    p = dict(u=user, id=payload.id, f=payload.field, v=json.dumps(payload.value))
    if payload.id:
        sql = """UPDATE health_facts SET field=:f,value_json=CAST(:v AS jsonb),confirmed_at=now(),updated_at=now(),revision=revision+1 WHERE user_id=:u AND id=:id"""
    else:
        sql = """INSERT INTO health_facts(user_id,field,value_json,source_ref) VALUES(:u,:f,CAST(:v AS jsonb),'self')"""
    return db.execute(text(sql + " RETURNING id,revision"), p).one()
