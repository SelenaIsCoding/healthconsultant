"""Blinded synthetic generation probe. No patient data or gold labels sent."""

import os, json, hashlib, time, asyncio, random
from pathlib import Path
from dotenv import load_dotenv
from openai import AsyncOpenAI
from backend.workflow.nodes import pre_risk_check, route_after_pre_risk

DATA = Path(__file__).resolve().parents[1] / "eval/wiki_rag"


async def main():
    load_dotenv()
    client = AsyncOpenAI(
        api_key=os.environ["OPENAI_API_KEY"],
        base_url=os.environ["OPENAI_API_BASE"],
        timeout=45,
        max_retries=1,
    )
    model = os.environ["OPENAI_API_MODEL"]
    sources = json.loads((DATA / "sources_manifest.json").read_text())
    cases = [s.split("\t") for s in (DATA / "holdout.tsv").read_text().splitlines()]
    rows = json.loads((DATA / "comparison_bge-m3.json").read_text())["rows"]
    cache = {}
    for r in rows:
        q = cases[r["case"] - 1][2]
        if route_after_pre_risk(await pre_risk_check({"user_input": q})) == "emergency":
            r["action"] = "emergency"
            continue
        prompt = dict(question=q, evidence={k: sources[k] for k in r["ids"]})
        key = hashlib.sha256(json.dumps(prompt).encode()).hexdigest()[:16]
        r["key"] = key
        cache[key] = prompt
    keys = list(cache)
    random.Random(98).shuffle(keys)
    results = {}
    totals = [0, 0]
    gate = asyncio.Semaphore(3)

    async def batch(group):
        async with gate:
            items = [dict(index=i, **cache[k]) for i, k in enumerate(group)]
            start = time.monotonic()
            response = await client.chat.completions.create(
                model=model,
                temperature=0,
                max_tokens=1200,
                response_format={"type": "json_object"},
                messages=[
                    dict(
                        role="system",
                        content='每项独立回答虚构报告查询。只用该项 evidence，不引用其他项。缺资料写资料不足，不推断，不诊断。输出纯 JSON 对象，格式 {"answers":[{"index":0,"answer":"一句话","ids":["A1"]}]}，ids 只含直接支持答案的证据，缺资料时为空。',
                    ),
                    dict(role="user", content=json.dumps(items, ensure_ascii=False)),
                ],
            )
            totals[0] += response.usage.prompt_tokens
            totals[1] += response.usage.completion_tokens
            raw = response.choices[0].message.content
            answers = json.loads(raw)["answers"]
            assert sorted(a["index"] for a in answers) == list(range(len(group)))
            for a in answers:
                key = group[a["index"]]
                results[key] = dict(
                    answer=a["answer"],
                    ids=a["ids"],
                    batch_ms=round((time.monotonic() - start) * 1000),
                )

    async def checked(group):
        try:
            await batch(group)
        except (ValueError, KeyError, AssertionError, TypeError):
            if len(group) > 1:
                for k in group:
                    await checked([k])
            else:
                results[group[0]] = dict(answer="", ids=[], error="invalid")

    await checked(keys[:1])
    await asyncio.gather(*(checked(keys[i : i + 1]) for i in range(1, len(keys))))
    for r in rows:
        if "key" not in r:
            continue
        r["generated"] = results[r["key"]]
    output = dict(model=model, tokens=totals, unique=len(cache), rows=rows)
    (DATA / "answer_probe.json").write_text(
        json.dumps(output, ensure_ascii=False) + "\n"
    )
    print(model, totals, len(cache))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        raise SystemExit((type(exc).__name__, getattr(exc, "status_code", None)))
