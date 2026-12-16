import pytest
from eval.memory.smoke import cases, run_case


def test_smoke_manifest():
    assert len({c["question"] for c in cases}) == len(cases) == 10


@pytest.mark.parametrize("case", cases, ids=lambda case: case["id"])
def test_memory_smoke(postgres_url, case):
    assert run_case(case) == case["expected"]
