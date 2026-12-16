"""Tests for structured OCR report extraction and confirmation behavior."""

import asyncio

from backend.skills import (
    ReportReaderSkill,
    SkillContext,
    confirm_report_fields,
    parse_report_ocr,
)
from backend.schemas import TaskSpec


def block(text, x, y, confidence=0.99):
    return {
        "text": text,
        "bbox": [[x, y], [x + 120, y], [x + 120, y + 12], [x, y + 12]],
        "confidence": confidence,
    }


def sample_ocr(metric_confidence=0.99):
    return {
        "confidence_threshold": 0.75,
        "pages": [
            {
                "page": 1,
                "blocks": [
                    block("血常规检验报告", 10, 10),
                    block("报告日期：2026-08-09", 10, 30),
                    block(
                        "白细胞计数 11.2 ×10^9/L 3.5-9.5 ↑",
                        10,
                        50,
                        metric_confidence,
                    ),
                    block("血红蛋白 135 g/L 115-150", 10, 70),
                ],
            }
        ],
    }


def test_report_reader_extracts_fields_flags_and_coordinates():
    report = parse_report_ocr(sample_ocr())

    assert report.report_type == "血常规"
    assert report.report_date == "2026-08-09"
    assert len(report.metrics) == 2
    assert report.metrics[0].name == "白细胞计数"
    assert report.metrics[0].numeric_value == 11.2
    assert report.metrics[0].unit == "×10^9/L"
    assert report.metrics[0].reference_low == 3.5
    assert report.metrics[0].reference_high == 9.5
    assert report.metrics[0].abnormal_flag == "high"
    assert report.metrics[0].source.page == 1
    assert report.metrics[0].source.bbox == [
        [10.0, 50.0],
        [130.0, 50.0],
        [130.0, 62.0],
        [10.0, 62.0],
    ]


def test_low_confidence_metric_requires_confirmation_before_interpretation():
    report = parse_report_ocr(sample_ocr(metric_confidence=0.51))

    assert report.requires_confirmation is True
    assert report.confirmation_fields[0].field_path == "metrics[0]"
    assert report.confirmation_fields[0].source.confidence == 0.51
    assert report.abnormal_alerts == []
    assert "确认前不生成" in report.summary

    confirmed = confirm_report_fields(report.model_dump(mode="json"))
    assert confirmed.requires_confirmation is False
    assert confirmed.confirmation_fields == []
    assert confirmed.metrics[0].requires_confirmation is False
    assert confirmed.abnormal_alerts


def test_interpretation_is_non_diagnostic_and_includes_care_advice():
    report = parse_report_ocr(sample_ocr())
    rendered = " ".join(
        [
            report.summary,
            *report.abnormal_alerts,
            *report.care_advice,
            report.disclaimer,
        ]
    )

    assert "超出报告所列参考区间" in rendered
    assert "结合症状、病史和其他检查" in rendered
    assert "及时急诊就医" in rendered
    assert "确诊" not in rendered
    assert "不能替代" in rendered


def test_report_reader_skill_uses_attachment_ocr_metadata():
    async def invoke():
        skill = ReportReaderSkill()
        return await skill.run(
            SkillContext(
                task=TaskSpec(
                    task_id="report",
                    label="report_interpretation",
                    instruction="read report",
                ),
                user_input="请解释报告",
                metadata={
                    "attachments": [
                        {
                            "file_id": "file-1",
                            "metadata": {"ocr": sample_ocr()},
                        }
                    ]
                },
            )
        )

    output = asyncio.run(invoke())
    assert output["reports"][0]["file_id"] == "file-1"
    assert output["reports"][0]["report"]["metrics"][0]["name"] == "白细胞计数"
