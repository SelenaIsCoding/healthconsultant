import json, re
from datetime import date
from sqlalchemy import text
from fastapi import HTTPException

UNITS = {
    "TG": "mmol/L",
    "甘油三酯": "mmol/L",
    "血糖": "mmol/L",
    "GLU": "mmol/L",
    "ALT": "U/L",
    "肌酐": "μmol/L",
    "CREA": "μmol/L",
    "WBC": "10^9/L",
    "白细胞计数": "10^9/L",
    "LDL-C": "mmol/L",
}
NUMBER = r"[<>≤≥]?-?\d{1,8}(?:\.\d{1,6})?"


def timeline(db, user):
    rows = db.execute(
        text(
            """SELECT file_id,metadata FROM files WHERE user_id=:u AND status='ready'
    AND expires_at::timestamptz>now() ORDER BY created_at DESC"""
        ),
        dict(u=user),
    )
    result = []
    for fid, raw in rows:
        report = json.loads(raw).get("report") or {}
        if report.get("requires_confirmation"):
            continue
        for idx, m in enumerate(report.get("metrics", [])):
            if m.get("requires_confirmation"):
                continue
            rev = db.execute(
                text(
                    "SELECT revision,value FROM report_corrections WHERE file_id=:f AND metric=:m ORDER BY revision DESC LIMIT 1"
                ),
                dict(f=fid, m=idx),
            ).first()
            value = rev.value if rev else m["value"]
            try:
                day = date.fromisoformat(report["report_date"]).isoformat()
            except (TypeError, ValueError, KeyError):
                day = None
            unit = m.get("unit")
            result.append(
                dict(
                    file_id=fid,
                    metric=idx,
                    name=m["name"],
                    value=value,
                    original=m["value"],
                    revision=rev.revision if rev else 0,
                    unit=unit,
                    date=day,
                    source=m.get("source", {}),
                    comparable=bool(
                        day
                        and unit
                        and UNITS.get(m["name"]) == unit
                        and re.fullmatch(r"-?\d+(?:\.\d+)?", value)
                    ),
                )
            )
    return sorted(result, key=lambda m: m["date"] or "", reverse=True)


def correct(db, user, fid, index, revision, value):
    if not re.fullmatch(NUMBER, value):
        raise HTTPException(422, "请填写数值和比较符")
    if not db.scalar(
        text("SELECT file_id FROM files WHERE file_id=:f AND user_id=:u FOR UPDATE"),
        dict(f=fid, u=user),
    ):
        raise HTTPException(404)
    m = next(
        (m for m in timeline(db, user) if m["file_id"] == fid and m["metric"] == index),
        None,
    )
    if not m:
        raise HTTPException(404)
    if revision != m["revision"]:
        raise HTTPException(409, "请刷新档案")
    db.execute(
        text(
            "INSERT INTO report_corrections(file_id,metric,revision,value) VALUES(:f,:i,:r,:v)"
        ),
        dict(f=fid, i=index, r=revision + 1, v=value),
    )
    db.execute(
        text(
            """SELECT forget_context(cid,first_id) FROM (SELECT conversation_id cid,min(id) first_id FROM messages WHERE user_id=:u AND metadata::jsonb->'file_ids' ? :f GROUP BY conversation_id) t"""
        ),
        dict(u=user, f=fid),
    )


def safe_files(db, user, files):
    if not files:
        return []
    allowed = db.scalar(
        text("SELECT cloud_reports FROM users WHERE user_id=:u"), dict(u=user)
    )
    rows = timeline(db, user) if allowed else []
    result = []
    for f in files:
        metrics = [
            dict(
                name=m["name"],
                value=m["value"],
                unit=m["unit"],
                source={"page": m["source"].get("page", 1)},
            )
            for m in rows
            if m["file_id"] == f["file_id"]
            and m["name"] in UNITS
            and (
                m["unit"] in (None, UNITS[m["name"]])
                or (m["unit"] == "mg/dL" and UNITS[m["name"]] in ("mmol/L", "μmol/L"))
            )
            and re.fullmatch(NUMBER, m["value"])
        ]
        if metrics:
            result.append(
                dict(
                    user_id=user,
                    file_id=f["file_id"],
                    status="ready",
                    metadata={"report": {"metrics": metrics}},
                )
            )
    return result
