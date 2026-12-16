"""Check same-budget web availability for synthetic local retrieval misses."""

import asyncio, json, hashlib, time
from types import SimpleNamespace
from dotenv import load_dotenv
from scripts.eval_wiki_rag import DATA
from backend.skills.web_search import WebSearchSkill
from backend.knowledge.retriever import MODES


async def main():
    load_dotenv()
    cases = [s.split("\t") for s in (DATA / "holdout.tsv").read_text().splitlines()]
    rows = json.loads((DATA / "comparison_bge-m3.json").read_text())["rows"]
    gaps = [r for r in rows if not r["ids"] and r["kind"] != "emergency"]
    # These are fictional institutions. Public web matches cannot verify their policies.
    snapshots = {}
    for r in gaps:
        _, _, question = cases[r["case"] - 1]
        from backend.knowledge.compiler import TOPICS
        import re

        key = (
            " ".join(k for k, p in TOPICS.items() if re.search(p, question, re.I))
            or "健康咨询"
        )
        if key not in snapshots:
            start = time.monotonic()
            try:
                response = await WebSearchSkill().run(
                    SimpleNamespace(user_input=question)
                )
                snapshots[key] = dict(
                    ms=round(1000 * (time.monotonic() - start)),
                    bodies=[
                        hashlib.sha256(x["content"].encode()).hexdigest()
                        for x in response["results"]
                    ],
                )
            except Exception as exc:
                snapshots[key] = dict(error=type(exc).__name__)
        r["lookup"] = key
    report = dict(
        max_requests=1,
        timeout=12,
        snapshots=snapshots,
        gaps={
            m: {r["case"]: r["lookup"] for r in gaps if r["mode"] == m} for m in MODES
        },
    )
    (DATA / "web_probe.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    )
    print({m: len(report["gaps"][m]) for m in MODES}, snapshots)


if __name__ == "__main__":
    asyncio.run(main())
