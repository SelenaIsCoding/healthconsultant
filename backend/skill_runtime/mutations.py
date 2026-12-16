import hashlib, json
from sqlalchemy import text
from fastapi import HTTPException


def digest(*parts):
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, default=str).encode()
    ).hexdigest()


def mutate(db, user, key, scope, body, operation):
    if not key.strip() or len(key) > 128:
        raise HTTPException(422, "请输入有效的幂等键")
    args = dict(u=user, k=key, d=digest(scope, body))
    db.execute(text("SELECT user_id FROM users WHERE user_id=:u FOR UPDATE"), args)
    previous = db.execute(
        text("SELECT * FROM skill_mutations WHERE user_id=:u AND request_key=:k"), args
    ).first()
    if previous:
        if previous.fingerprint != args["d"]:
            raise HTTPException(409, "重复请求内容不一致")
        return dict(id=str(previous.object_id), revision=previous.revision)
    oid, revision = operation()
    db.execute(
        text("INSERT INTO skill_mutations VALUES(:u,:k,:d,:id,:v)"),
        dict(args, id=oid, v=revision),
    )
    return dict(id=str(oid), revision=revision)
