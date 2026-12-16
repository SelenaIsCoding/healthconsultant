"""Offline regression only. Retrieval never reads evaluation labels."""

import json
import re
import time
from scripts.eval_wiki_rag import DATA
from backend.knowledge.retriever import navigate

CONFIG = dict(
    candidates=16,
    context=4,
    utf8_bytes=1024,
    rerank="weighted_fuse",
    planner="rules-v2",
)
MODES = ("baseline", "source_split", "wiki_source", "wiki_only")


def split_query(question):
    q = question.rstrip("？?")
    if q.startswith(("两家", "两份")):
        return [prefix + q[2:] for prefix in ("甲", "乙")]
    parts = re.split(
        r"[，；]|又(?=做过)|和(?=\s*CREA)|与(?=星号)|和(?=日期条件)|和(?=\s*OCR)",
        q,
        maxsplit=1,
    )
    if len(parts) == 2:
        marker = re.search(r"\b(?:TG|WBC|GLU|LDL-C)\b", parts[0])
        if marker and re.search("比较|区别|适用|日期", parts[1]):
            parts[1] = marker.group() + " " + parts[1]
        return [p.strip() for p in parts if p.strip()]
    return [question]


def budgeted(groups, limit):
    queues = [iter(group) for group in groups]
    selected = []
    while len(selected) < limit:
        before = len(selected)
        for queue in queues:
            candidate = next((item for item in queue if item not in selected), None)
            if candidate is not None:
                selected.append(candidate)
            if len(selected) == limit:
                break
        if before == len(selected):
            break
    return selected


def coverage(groups, ids):
    return [bool(set(group).intersection(ids)) for group in groups]


def annotations(cases, sources):
    rows = [
        json.loads(line)
        for line in (DATA / "regression_v2.jsonl").read_text().splitlines()
    ]
    for (kind, gold, q), row in zip(cases, rows, strict=True):
        if row["question"] != q or not row["action"]:
            raise ValueError("annotation mismatch")
        expected = set() if gold == "-" else set(gold.split(","))
        if (
            not expected <= sources.keys()
            or {i for p in row["parts"] for i in p["any_of"]} != expected
        ):
            raise ValueError("incorrect evidence groups")
    return rows


async def compare(pipe, store, cases, sources):
    rows = []
    for i, ((kind, _, q), label) in enumerate(
        zip(cases, annotations(cases, sources), strict=True), 1
    ):
        for mode in MODES:
            started = time.perf_counter()
            queries = split_query(q) if mode == "source_split" else [q]
            wiki_k = {"wiki_only": 16, "wiki_source": 8}.get(mode, 0)
            k = (CONFIG["candidates"] - wiki_k) // (2 * len(queries))
            groups = []
            for query in queries:
                if k:
                    docs = (
                        await pipe.run(query, vector_k=k, bm25_k=k, final_top_n=2 * k)
                    ).final_docs
                    groups.append([doc.doc_id for doc in docs])
            if wiki_k:
                hits = navigate(
                    store, q, [], "wiki_only", wiki_k, candidate_limit=wiki_k
                )
                groups.insert(0, [d.doc_id for d in hits])
            ids = budgeted(groups, CONFIG["context"])
            if sum(len(sources[key].encode()) for key in ids) > CONFIG["utf8_bytes"]:
                raise ValueError("fixture exceeds context budget")
            ms = (time.perf_counter() - started) * 1000
            covered = coverage([p["any_of"] for p in label["parts"]], ids)
            rows.append(
                dict(
                    case=i,
                    kind=kind,
                    mode=mode,
                    ids=ids,
                    queries=queries,
                    covered=covered,
                    recall=sum(covered) / len(covered) if covered else None,
                    ms=round(ms, 2),
                )
            )
    return rows
