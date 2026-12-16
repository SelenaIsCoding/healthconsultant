import json
from scripts.eval_wiki_rag import DATA
from scripts.wiki_v2 import split_query, budgeted, coverage, annotations


def test_multi_intent_without_access_to_gold():
    assert split_query("甲报告 TG 的 H 怎么看，能和乙直接比较吗？") == [
        "甲报告 TG 的 H 怎么看",
        "TG 能和乙直接比较吗",
    ]
    assert (
        split_query("甲 ALT 的 L 代表什么，识别有疑问怎么办？")[1] == "识别有疑问怎么办"
    )
    assert split_query("两家中心星号各有什么含义？") == [
        "甲中心星号各有什么含义",
        "乙中心星号各有什么含义",
    ]


def test_shared_budget_dedup_and_alternatives():
    assert budgeted([["A", "B", "C"], ["A", "D", "E"]], 4) == ["A", "D", "B", "E"]
    assert coverage([["A", "B"], ["C"]], ["B"]) == [True, False]


def test_annotations_cover_regression():
    cases = [
        line.split("\t") for line in (DATA / "holdout.tsv").read_text().splitlines()
    ]
    labels = annotations(
        cases, json.loads((DATA / "sources_manifest.json").read_text())
    )
    assert len(labels) == 60
    assert labels[10]["parts"][0]["point"] == "H 的含义"
    assert labels[50]["action"] == "escalate"


def test_unsplit_question_is_identical_to_baseline():
    assert split_query("甲中心的 TG 是什么？") == ["甲中心的 TG 是什么？"]
