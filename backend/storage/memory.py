"""Versioned personal facts. Only authenticated service callers supply owner_id."""

from contextlib import contextmanager
import hashlib
import json
from backend.db_utils.db_utils import get_db_conn


class MemoryConflict(Exception):
    pass


class MemoryNotFound(Exception):
    pass


@contextmanager
def transaction():
    db = get_db_conn()
    try:
        yield db
        db.commit()
    finally:
        db.close()


SELECT = """SELECT f.*,v.version_id,value,unit,observed_at,valid_from,valid_to,recorded_at,
status,category,tags,importance,superseded_at,source_type,source_id,source_version,cloud
FROM memory_facts f JOIN memory_versions v USING(owner_id,fact_id)
JOIN memory_sources s USING(owner_id,version_id) """


LIVE_SOURCE = """AND (source_type!='file' OR EXISTS(SELECT 1 FROM files WHERE file_id=s.source_id AND user_id=f.owner_id AND expires_at::timestamptz>now()))"""


def legacy_items(owner):
    from backend.db_utils import db_list_memories

    return [
        {k: v for k, v in row.items() if k not in {"metadata", "user_id"}}
        for row in db_list_memories(owner)
    ]


def save_legacy(owner, data):
    from backend.db_utils import db_upsert_memory

    memory_id = db_upsert_memory(owner, source="frontend_manual", **data)
    return next(item for item in legacy_items(owner) if item["memory_id"] == memory_id)


def delete_legacy(owner, fact_id):
    with transaction() as db:
        return bool(
            db.execute(
                "DELETE FROM memories WHERE user_id=? AND memory_id=? AND is_active=1 RETURNING memory_id",
                (owner, fact_id),
            ).fetchone()
        )


class MemoryStore:
    def versions(self, owner, fact_id):
        with transaction() as db:
            return db.execute(
                SELECT
                + f"""WHERE owner_id=? AND fact_id=? {LIVE_SOURCE}
                ORDER BY recorded_at DESC, valid_from DESC NULLS LAST""",
                (owner, fact_id),
            ).fetchall()

    def read(
        self,
        owner_id,
        *,
        at=None,
        purpose="read",
        history=False,
        include_pending=False,
        fact_id=None,
        known_at=None,
    ):
        if any(t is not None and t.utcoffset() is None for t in (at, known_at)):
            raise ValueError
        if purpose not in ("read", "cloud"):
            raise ValueError
        with transaction() as db:
            return db.execute(
                SELECT
                + f"""WHERE owner_id=?
            AND recorded_at<=coalesce(?,clock_timestamp())
            AND (superseded_at IS NULL OR superseded_at>?)
            AND (status='confirmed' OR ?) AND (?='read' OR (cloud AND (source_type!='file' OR EXISTS(SELECT 1 FROM users WHERE user_id=f.owner_id AND cloud_reports))))
            {LIVE_SOURCE}
            AND fact_id=coalesce(?,fact_id)
            AND (observed_at IS NULL OR (CASE WHEN ? THEN observed_at<=coalesce(?,now()) ELSE observed_at=? END))
            AND (valid_from IS NULL OR valid_from<=coalesce(?,now()))
            AND (valid_to IS NULL OR valid_to>coalesce(?,now()))
            ORDER BY observed_at DESC NULLS LAST, recorded_at DESC""",
                (
                    owner_id,
                    known_at,
                    known_at,
                    include_pending,
                    purpose,
                    fact_id,
                    history,
                    at,
                    at,
                    at,
                    at,
                ),
            ).fetchall()

    def delete_source(self, owner_id, source_type, source_id):
        with transaction() as db:
            return db.execute(
                "SELECT erase_memory_source(?,?,?) AS count",
                (owner_id, source_type, source_id),
            ).fetchone()["count"]

    def claim_cleanup(self):
        """Reserve one task. A crashed worker loses its lease after one minute."""
        with transaction() as db:
            return db.execute(
                """
            WITH task AS (
                SELECT owner_id,fact_id,generation FROM memory_cleanup
                WHERE lease_until IS NULL OR lease_until<=now()
                ORDER BY attempts,generation LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            UPDATE memory_cleanup AS c SET lease_until=now()+interval '1 minute',
                attempts=c.attempts+1 FROM task
            WHERE (c.owner_id,c.fact_id,c.generation)=(task.owner_id,task.fact_id,task.generation)
            RETURNING c.*
            """
            ).fetchone()

    def finish_cleanup(self, job, *, failed=False):
        pair = (job["owner_id"], job["fact_id"])
        key = (*pair, job["generation"], job["attempts"])
        with transaction() as db:
            fact = db.execute(
                "SELECT generation FROM memory_facts WHERE owner_id=? AND fact_id=? FOR UPDATE",
                pair,
            ).fetchone()
            if not fact:
                return False
            current = fact["generation"] == job["generation"]
            command = "DELETE FROM memory_cleanup"
            if failed and current:
                command = (
                    "UPDATE memory_cleanup SET lease_until=NULL,error_code='retry'"
                )
            if (
                not db.execute(
                    command
                    + """ WHERE owner_id=? AND fact_id=? AND generation=?
                AND attempts=? AND lease_until>now() RETURNING 1""",
                    key,
                ).fetchone()
                or not current
            ):
                return False
            if not failed:
                db.execute(
                    """DELETE FROM memory_index i USING memory_versions v
                WHERE v.owner_id=? AND v.fact_id=? AND v.owner_id=i.owner_id
                AND i.version_id=v.version_id AND i.generation<?""",
                    (*pair, job["generation"]),
                )
            return True

    def mutate(
        self,
        owner_id,
        *,
        request_id,
        action,
        operation_id="1",
        expected_generation=0,
        fact_id=None,
        version_id=None,
        predicate=None,
        kind="semantic",
        value=None,
        unit=None,
        observed_at=None,
        valid_from=None,
        valid_to=None,
        source_type="manual",
        source_id=None,
        source_version="1",
        confirmed=False,
        category="context",
        tags=None,
        importance=5,
        cloud=False,
    ):
        for instant in (valid_from, valid_to, observed_at):
            if instant is not None and instant.utcoffset() is None:
                raise ValueError
        if kind not in ("semantic", "health", "episodic"):
            raise ValueError
        payload = dict(locals())
        payload.pop("self")
        fingerprint = hashlib.sha256(
            json.dumps(payload, sort_keys=True, default=str).encode()
        ).hexdigest()
        key = (owner_id, request_id, operation_id)
        with transaction() as db:
            db.execute(
                "SELECT user_id FROM users WHERE user_id=? FOR UPDATE", (owner_id,)
            )
            replay = db.execute(
                "SELECT * FROM memory_operations WHERE owner_id=? AND request_id=? AND operation_id=?",
                key,
            ).fetchone()
            if replay:
                if replay["fingerprint"] != fingerprint:
                    raise MemoryConflict
                return replay["outcome"]
            if not fact_id and action == "ADD" and predicate:
                db.execute(
                    """INSERT INTO memory_facts(owner_id,predicate,kind,cardinality)
                VALUES(?,?,?,?) ON CONFLICT DO NOTHING""",
                    (owner_id, predicate, kind, "point" if observed_at else "single"),
                )
                fact_id = db.execute(
                    "SELECT fact_id FROM memory_facts WHERE owner_id=? AND predicate=? AND kind=?",
                    (owner_id, predicate, kind),
                ).fetchone()["fact_id"]
            pair = (owner_id, fact_id)
            fact = db.execute(
                "SELECT * FROM memory_facts WHERE owner_id=? AND fact_id=? FOR UPDATE",
                pair,
            ).fetchone()
            if not fact:
                raise MemoryNotFound
            if fact["generation"] != expected_generation:
                raise MemoryConflict
            rows = db.execute(
                SELECT + " WHERE owner_id=? AND fact_id=? AND superseded_at IS NULL",
                pair,
            ).fetchall()
            old = next((v for v in rows if v["version_id"] == version_id), None)
            if version_id and not old:
                raise MemoryNotFound
            if action in ("DELETE", "EXPIRE"):
                db.execute(
                    "DELETE FROM memory_versions WHERE owner_id=? AND fact_id=?", pair
                )
                status = "deleted"
            elif action == "REVOKE":
                db.execute(
                    "UPDATE memory_sources SET cloud=false WHERE owner_id=? AND version_id IN (SELECT version_id FROM memory_versions WHERE owner_id=? AND fact_id=?)",
                    (owner_id, *pair),
                )
                status = "revoked"
            elif action == "NOOP":
                status = "unchanged"
            else:
                if action not in ("ADD", "CONFIRM", "SUPERSEDE", "CORRECT", "UPDATE"):
                    raise ValueError
                if action != "ADD":
                    if not old:
                        raise MemoryNotFound
                    if action == "CONFIRM":
                        if old["status"] != "pending":
                            raise MemoryConflict
                        confirmed = True
                        value = old["value"]
                    if action == "SUPERSEDE":
                        if (
                            not valid_from
                            or old["observed_at"]
                            or (old["valid_from"] and old["valid_from"] >= valid_from)
                        ):
                            raise ValueError
                    else:
                        observed_at = observed_at or old["observed_at"]
                        valid_from = valid_from or old["valid_from"]
                        valid_to = valid_to or old["valid_to"]
                        source_type, source_id, source_version, cloud = (
                            old[k]
                            for k in (
                                "source_type",
                                "source_id",
                                "source_version",
                                "cloud",
                            )
                        )
                    category, tags, importance = (
                        old["category"],
                        old["tags"],
                        old["importance"],
                    )
                    unit = unit or old["unit"]
                if not value or (valid_from and valid_to and valid_from >= valid_to):
                    raise ValueError
                if fact["kind"] == "health" and not (unit and observed_at):
                    raise ValueError
                if bool(observed_at) != (fact["cardinality"] == "point"):
                    raise ValueError
                if source_type == "file":
                    if not db.execute(
                        "SELECT 1 FROM files WHERE user_id=? AND file_id=? AND expires_at::timestamptz>now() FOR SHARE",
                        (owner_id, source_id),
                    ).fetchone():
                        raise MemoryNotFound
                elif source_type == "conversation":
                    if not db.execute(
                        "SELECT 1 FROM conversations WHERE user_id=? AND conversation_id=? FOR SHARE",
                        (owner_id, source_id),
                    ).fetchone():
                        raise MemoryNotFound
                elif source_type != "manual":
                    raise ValueError
                for v in rows:
                    if v is old or v["status"] != "confirmed":
                        continue
                    if observed_at != v["observed_at"]:
                        continue
                    if valid_from and v["valid_to"] and valid_from >= v["valid_to"]:
                        continue
                    if valid_to and v["valid_from"] and valid_to <= v["valid_from"]:
                        continue
                    if action == "CONFIRM":
                        raise MemoryConflict
                    confirmed = False
                status = "confirmed" if confirmed else "pending"
                stamp = db.execute("SELECT clock_timestamp() AS t").fetchone()["t"]
                if old and (confirmed or old["status"] == "pending"):
                    db.execute(
                        "UPDATE memory_versions SET superseded_at=? WHERE owner_id=? AND version_id=?",
                        (stamp, owner_id, version_id),
                    )
                    if action == "SUPERSEDE":
                        insert_version(
                            db,
                            pair,
                            value=old["value"],
                            unit=old["unit"],
                            observed_at=None,
                            valid_from=old["valid_from"],
                            valid_to=valid_from,
                            status=old["status"],
                            stamp=stamp,
                            previous=version_id,
                            source_type=old["source_type"],
                            source_id=old["source_id"],
                            source_version=old["source_version"],
                            cloud=old["cloud"],
                            category=category,
                            tags=tags,
                            importance=importance,
                        )
                version_id = insert_version(
                    db,
                    pair,
                    value=value,
                    unit=unit,
                    observed_at=observed_at,
                    valid_from=valid_from,
                    valid_to=valid_to,
                    status=status,
                    stamp=stamp,
                    previous=version_id,
                    source_type=source_type,
                    source_id=source_id or request_id,
                    source_version=source_version,
                    cloud=cloud,
                    category=category,
                    tags=tags,
                    importance=importance,
                )
            if action != "NOOP":
                db.execute(
                    "UPDATE memory_facts SET generation=generation+1 WHERE owner_id=? AND fact_id=?",
                    pair,
                )
                expected_generation += 1
                db.execute(
                    "INSERT INTO memory_cleanup(owner_id,fact_id,generation) VALUES(?,?,?)",
                    (*pair, expected_generation),
                )
            result = dict(
                fact_id=fact_id,
                version_id=version_id,
                generation=expected_generation,
                action=action,
                status=status,
            )
            db.execute(
                "INSERT INTO memory_operations VALUES(?,?,?,?,?,?,?)",
                key + (fingerprint, fact["generation"], action, json.dumps(result)),
            )
            return result


def insert_version(
    db,
    pair,
    *,
    category,
    tags,
    importance,
    value,
    unit,
    observed_at,
    valid_from,
    valid_to,
    status,
    stamp,
    previous,
    source_type,
    source_id,
    source_version,
    cloud,
):
    vid = db.execute(
        """INSERT INTO memory_versions(owner_id,fact_id,value,unit,observed_at,valid_from,valid_to,status,recorded_at,previous_id,category,tags,importance)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING version_id""",
        pair
        + (
            value,
            unit,
            observed_at,
            valid_from,
            valid_to,
            status,
            stamp,
            previous,
            category,
            json.dumps(tags if tags is not None else ["manual"]),
            importance,
        ),
    ).fetchone()["version_id"]
    db.execute(
        "INSERT INTO memory_sources(owner_id,version_id,source_type,source_id,source_version,cloud) VALUES(?,?,?,?,?,?)",
        (pair[0], vid, source_type, source_id, source_version, cloud),
    )
    return vid
