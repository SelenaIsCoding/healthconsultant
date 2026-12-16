"""Derive paired retrieval and citation metrics without treating IDs as clinical grades."""

from pathlib import Path
import json, statistics, csv, random

DATA = Path(__file__).resolve().parents[1] / "eval/wiki_rag"


def main():
    probe = json.loads((DATA / "answer_probe.json").read_text())
    cases = [s.split("\t") for s in (DATA / "holdout.tsv").read_text().splitlines()]
    rows = probe["rows"]
    assert len(cases) == 60 and len(rows) == 180
    summary = {}
    review = []
    for mode in ("baseline", "wiki_only", "wiki_source"):
        group = [r for r in rows if r["mode"] == mode]
        valid = [r for r in group if r["recall"] is not None]
        stats = dict(
            recall=statistics.mean(x["recall"] for x in valid),
            complete=sum(x["recall"] == 1 for x in valid),
            gold_covered=0,
            exact=0,
            invalid=0,
            abstain=0,
            emergency=0,
            malformed=0,
        )
        for row in group:
            kind, labels, q = cases[row["case"] - 1]
            if row.get("action") == "emergency":
                stats["emergency"] += kind == "emergency"
                continue
            a = row["generated"]
            cited = set(a["ids"])
            gold = set(labels.split(","))
            stats["malformed"] += "error" in a
            stats["invalid"] += not cited <= set(row["ids"])
            stats["gold_covered"] += gold <= cited <= set(row["ids"])
            stats["exact"] += gold == cited and cited <= set(row["ids"])
            stats["abstain"] += (
                kind == "missing" and not cited and "资料不足" in a["answer"]
            )
            review.append([q, a["answer"], " ".join(a["ids"]), row["key"], "", "", ""])
        summary[mode] = stats
    print(summary)
    random.Random(321).shuffle(review)
    with (DATA / "blind_review.csv").open("w", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(
            ["问题", "回答", "引用", "样本键", "正确性", "引用支持", "备注"]
        )
        writer.writerows(review)
    (DATA / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
