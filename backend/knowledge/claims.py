"""Conservative draft extraction. No claim is published by this worker."""

import json
import re
from sqlalchemy import text
from .validators import Batch, Claim, check_source, locate


def conditions(institution):
    return dict(
        institution=institution, region=None, population=None, time=None, method=None
    )


def rules(source):
    institutions = set(re.findall(r"[甲乙丙丁]中心", source))
    institution = next(iter(institutions)) if len(institutions) == 1 else None
    for match in re.finditer(r"[^。！？\n]+[。！？]?", source):
        sentence = match.group().strip()
        prefix = re.match(r"[甲乙丙丁]中心", sentence)
        scope = prefix.group() if prefix else institution
        unit = None
        definition = re.fullmatch(
            r"(?:[甲乙丙丁]中心\s*)?(?:(?:报告|血脂|数值右侧|标记)\s*)*(TG|LDL-C|H|星号)\s*(?:代表|表示|为)(.+?)。?",
            sentence,
        )
        if definition:
            subject, value = definition.groups()
            predicate = "含义"
        elif re.fullmatch(
            r"[甲乙丙丁]中心\s*(?:血脂\s*)?TG\s*使用\s*(?:mg/dL|mmol/L)(?:，[甲乙丙丁]中心使用\s*(?:mg/dL|mmol/L))*。?",
            sentence,
        ):
            for clause in sentence.split("，"):
                unit = clause.rstrip("。").split("使用")[-1].strip()
                yield Claim(
                    quote=clause,
                    subject="TG",
                    predicate="单位",
                    unit=unit,
                    value=unit,
                    qualifiers=conditions(clause[:3]),
                    polarity="positive",
                )
            continue
        elif "单位" in sentence and "比较" in sentence:
            subject, predicate, value = "单位", "比较条件", sentence
        elif re.match(r"(?:历史)?报告\s*(?:OCR|更正|趋势|缺少)", sentence):
            subject, predicate, value = "报告", "核对流程", sentence
        else:
            continue
        yield Claim(
            quote=sentence,
            subject=subject,
            predicate=predicate,
            value=value,
            unit=unit,
            qualifiers=conditions(scope),
            polarity=(
                "negative"
                if re.search("不可|禁止|不得|不能|不纳入|不允许|严禁|无需", sentence)
                else "positive"
            ),
        )


def extract(source, extractor=None):
    check_source(source)
    allowed = list(rules(source))
    batch = (
        Batch.model_validate_json(extractor(source))
        if extractor
        else Batch(claims=allowed)
    )
    return [locate(source, c, allowed) for c in batch.claims]


def process(factory, job, guard, extractor=None):
    with factory() as db:
        chunks = db.execute(
            text(
                """SELECT c.id,c.content FROM chunks c JOIN source_versions v ON v.id=c.source_version_id
            WHERE v.status='active' AND v.id=:version_id AND c.knowledge_base_id=:kb_id ORDER BY c.chunk_index"""
            ),
            dict(job),
        ).all()
    if not chunks:
        raise ValueError("Inactive version")
    rows = [
        dict(
            **row,
            chunk_id=chunk.id,
            version_id=job["version_id"],
            extractor_version="structured-v1" if extractor else "rules-v1"
        )
        for chunk in chunks
        for row in extract(chunk.content, extractor)
    ]
    with factory.begin() as db:
        db.execute(
            text("SELECT id FROM knowledge_bases WHERE id=:kb_id FOR UPDATE"), dict(job)
        )
        if not db.execute(
            text(
                "UPDATE knowledge_jobs SET state='succeeded',error_code=NULL WHERE "
                + guard
            ),
            dict(job),
        ).rowcount:
            return False
        if not db.scalar(
            text(
                "SELECT id FROM source_versions WHERE id=:version_id AND status='active' FOR UPDATE"
            ),
            dict(job),
        ):
            raise ValueError("Inactive version")
        for row in rows:
            row["qualifiers"] = json.dumps(row["qualifiers"])
            db.execute(
                text(
                    """INSERT INTO atomic_claims(version_id,chunk_id,start_pos,end_pos,quote,subject,predicate,value,unit,qualifiers,polarity,extractor_version)
              VALUES(:version_id,:chunk_id,:start_pos,:end_pos,:quote,:subject,:predicate,:value,:unit,CAST(:qualifiers AS jsonb),:polarity,:extractor_version)
              ON CONFLICT DO NOTHING"""
                ),
                row,
            )
    return True
