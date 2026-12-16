import json
from sqlalchemy import text


def private_entries(db, user, pins):
    entries = {}
    rows = db.execute(
        text(
            """SELECT s.id,s.slug,s.active_version,v.version,v.definition_json,v.digest
    FROM user_skills s JOIN user_skill_versions v ON s.id=v.skill_id
    AND v.version=COALESCE(CAST(CAST(:pins AS jsonb) ->> ('user/' || s.id::text) AS integer),s.active_version)
    WHERE s.user_id=:u FOR SHARE"""
        ),
        dict(u=user, pins=json.dumps(pins)),
    )
    for row in rows:
        key = f"user/{row.id}"
        d = row.definition_json
        entries[key] = dict(
            skill_id=key,
            origin="user",
            name=row.slug,
            display_name=d["display_name"],
            description=d["description"],
            definition=d,
            version=str(row.version),
            digest=row.digest,
            enabled=True,
            allow_auto=False,
            invocation="explicit",
            tools=d["tools"],
            children=d["children"],
            resources=[],
        )
    return entries
