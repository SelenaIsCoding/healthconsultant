"""Coordinate-aware medical report extraction and conservative interpretation."""

import re
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from .base import Skill, SkillContext


class AbnormalFlag(str, Enum):
    HIGH = "high"
    LOW = "low"
    NORMAL = "normal"
    ABNORMAL = "abnormal"
    UNKNOWN = "unknown"


class SourceLocation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page: int = Field(..., ge=1)
    bbox: List[List[float]]
    confidence: float = Field(..., ge=0, le=1)
    block_indexes: List[int]
    raw_text: str


class ReportMetric(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    value: str
    numeric_value: Optional[float] = None
    unit: Optional[str] = None
    reference_low: Optional[float] = None
    reference_high: Optional[float] = None
    reference_text: Optional[str] = None
    abnormal_flag: AbnormalFlag = AbnormalFlag.UNKNOWN
    source: SourceLocation
    requires_confirmation: bool = False


class ConfirmationField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_path: str
    value: str
    reason: str
    source: SourceLocation


class ParsedReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_type: str = "未知报告"
    report_type_source: Optional[SourceLocation] = None
    report_date: Optional[str] = None
    report_date_source: Optional[SourceLocation] = None
    metrics: List[ReportMetric] = Field(default_factory=list)
    confirmation_fields: List[ConfirmationField] = Field(default_factory=list)
    requires_confirmation: bool = False
    summary: str = ""
    abnormal_alerts: List[str] = Field(default_factory=list)
    care_advice: List[str] = Field(default_factory=list)
    disclaimer: str = "本解释仅用于健康信息参考，不能替代医生结合病史和检查作出的诊断。"


DATE_RE = re.compile(r"(?P<date>(?:19|20)\d{2}[年./-]\d{1,2}[月./-]\d{1,2}日?)")
NUMBER_RE = re.compile(r"(?<![A-Za-z])(?P<op>[<>≤≥]?)\s*(?P<number>-?\d+(?:\.\d+)?)")
RANGE_RE = re.compile(
    r"(?P<low>-?\d+(?:\.\d+)?)\s*(?:-|~|～|—|–|至)\s*(?P<high>-?\d+(?:\.\d+)?)"
)
REPORT_TYPES = (
    "血常规",
    "尿常规",
    "肝功能",
    "肾功能",
    "血脂",
    "血糖",
    "甲状腺功能",
    "生化检验",
    "检验报告",
    "检查报告",
)
FLAG_CHARS = {
    "↑": AbnormalFlag.HIGH,
    "H": AbnormalFlag.HIGH,
    "↓": AbnormalFlag.LOW,
    "L": AbnormalFlag.LOW,
}


def _union_bbox(blocks: List[Dict[str, Any]]) -> List[List[float]]:
    points = [point for block in blocks for point in block.get("bbox", [])]
    if not points:
        return []
    xs = [float(point[0]) for point in points]
    ys = [float(point[1]) for point in points]
    return [
        [min(xs), min(ys)],
        [max(xs), min(ys)],
        [max(xs), max(ys)],
        [min(xs), max(ys)],
    ]


def _block_geometry(block: Dict[str, Any]) -> Tuple[float, float, float]:
    bbox = block.get("bbox") or [[0, 0], [0, 0]]
    ys = [float(point[1]) for point in bbox]
    xs = [float(point[0]) for point in bbox]
    return (sum(ys) / len(ys), min(xs), max(ys) - min(ys))


def _page_lines(
    page: Dict[str, Any]
) -> List[Tuple[str, SourceLocation, List[Dict[str, Any]]]]:
    """Rebuild rows from OCR/PDF words while retaining their original boxes."""

    groups: List[List[Tuple[int, Dict[str, Any]]]] = []
    for index, block in sorted(
        enumerate(page.get("blocks", [])), key=lambda item: _block_geometry(item[1])[:2]
    ):
        center_y, _, height = _block_geometry(block)
        target = None
        for group in groups:
            group_y = sum(_block_geometry(item[1])[0] for item in group) / len(group)
            group_height = max(_block_geometry(item[1])[2] for item in group)
            if abs(center_y - group_y) <= max(3.0, min(height, group_height) * 0.6):
                target = group
                break
        (target if target is not None else groups.append([]) or groups[-1]).append(
            (index, block)
        )

    lines = []
    for group in groups:
        group.sort(key=lambda item: _block_geometry(item[1])[1])
        blocks = [item[1] for item in group]
        text = " ".join(str(block.get("text", "")).strip() for block in blocks).strip()
        if not text:
            continue
        location = SourceLocation(
            page=int(page.get("page", 1)),
            bbox=_union_bbox(blocks),
            confidence=min(float(block.get("confidence", 0.0)) for block in blocks),
            block_indexes=[item[0] for item in group],
            raw_text=text,
        )
        lines.append((text, location, blocks))
    return lines


def _normal_date(value: str) -> str:
    parts = re.findall(r"\d+", value)
    return "%04d-%02d-%02d" % tuple(int(part) for part in parts[:3])


def _metric_from_line(
    text: str, source: SourceLocation, threshold: float
) -> Optional[ReportMetric]:
    numbers = list(NUMBER_RE.finditer(text))
    reference_match = RANGE_RE.search(text)
    if not numbers or not reference_match:
        return None
    value_match = next(
        (item for item in numbers if item.start() < reference_match.start()), None
    )
    if value_match is None:
        return None
    name = text[: value_match.start()].strip(" :：|项目名称结果")
    if len(name) < 1 or DATE_RE.search(text) or name in {"年龄", "序号"}:
        return None
    value = value_match.group("op") + value_match.group("number")
    numeric_value = float(value_match.group("number"))
    reference_low = float(reference_match.group("low"))
    reference_high = float(reference_match.group("high"))
    unit_text = text[value_match.end() : reference_match.start()]
    unit_text = re.sub(
        r"(?:参考范围|参考区间|正常范围|范围|结果|单位)", "", unit_text
    ).strip(" :：|()")
    flag = AbnormalFlag.UNKNOWN
    for marker, parsed_flag in FLAG_CHARS.items():
        if marker in text:
            flag = parsed_flag
            break
    if flag == AbnormalFlag.UNKNOWN:
        if numeric_value < reference_low:
            flag = AbnormalFlag.LOW
        elif numeric_value > reference_high:
            flag = AbnormalFlag.HIGH
        else:
            flag = AbnormalFlag.NORMAL
    return ReportMetric(
        name=name,
        value=value,
        numeric_value=numeric_value,
        unit=unit_text or None,
        reference_low=reference_low,
        reference_high=reference_high,
        reference_text=reference_match.group(0),
        abnormal_flag=flag,
        source=source,
        requires_confirmation=source.confidence < threshold,
    )


def parse_report_ocr(ocr: Dict[str, Any]) -> ParsedReport:
    threshold = float(ocr.get("confidence_threshold", 0.75))
    report = ParsedReport()
    lines = [line for page in ocr.get("pages", []) for line in _page_lines(page)]
    for text, source, _ in lines:
        if report.report_type == "未知报告":
            matched_type = next((item for item in REPORT_TYPES if item in text), None)
            if matched_type:
                report.report_type = matched_type
                report.report_type_source = source
        if report.report_date is None:
            date_match = DATE_RE.search(text)
            if date_match:
                report.report_date = _normal_date(date_match.group("date"))
                report.report_date_source = source
        metric = _metric_from_line(text, source, threshold)
        if metric:
            report.metrics.append(metric)

    if report.report_type_source and report.report_type_source.confidence < threshold:
        report.confirmation_fields.append(
            ConfirmationField(
                field_path="report_type",
                value=report.report_type,
                reason="报告类型 OCR 置信度较低",
                source=report.report_type_source,
            )
        )
    if report.report_date_source and report.report_date_source.confidence < threshold:
        report.confirmation_fields.append(
            ConfirmationField(
                field_path="report_date",
                value=report.report_date or "",
                reason="报告日期 OCR 置信度较低",
                source=report.report_date_source,
            )
        )
    for index, metric in enumerate(report.metrics):
        if metric.requires_confirmation:
            report.confirmation_fields.append(
                ConfirmationField(
                    field_path="metrics[%d]" % index,
                    value="%s %s %s" % (metric.name, metric.value, metric.unit or ""),
                    reason="指标名称、数值、单位或参考区间 OCR 置信度较低",
                    source=metric.source,
                )
            )
    report.requires_confirmation = bool(report.confirmation_fields)
    _add_interpretation(report)
    return report


def confirm_report_fields(value: Dict[str, Any]) -> ParsedReport:
    """Mark the current structured values as user-verified and enable interpretation."""

    report = ParsedReport.model_validate(value)
    report.confirmation_fields = []
    report.requires_confirmation = False
    for metric in report.metrics:
        metric.requires_confirmation = False
    report.summary = ""
    report.abnormal_alerts = []
    report.care_advice = []
    _add_interpretation(report)
    return report


def _add_interpretation(report: ParsedReport) -> None:
    abnormal = [
        metric
        for metric in report.metrics
        if metric.abnormal_flag
        in {AbnormalFlag.HIGH, AbnormalFlag.LOW, AbnormalFlag.ABNORMAL}
    ]
    if report.requires_confirmation:
        report.summary = "部分关键字段识别置信度较低，确认前不生成报告解释。"
        report.care_advice = ["请先根据报告原图确认标记字段及其数值、单位和参考区间。"]
        return
    if not report.metrics:
        report.summary = "未从当前 OCR 内容中识别到带参考区间的定量指标。"
        report.care_advice = ["可上传更清晰、包含完整项目名称和参考区间的报告。"]
        return
    report.summary = "共提取 %d 项指标，其中 %d 项超出报告所列参考区间。" % (
        len(report.metrics),
        len(abnormal),
    )
    report.abnormal_alerts = [
        "%s为%s %s，报告参考区间为%s；该变化可能有多种原因，需结合症状、病史和其他检查判断。"
        % (
            metric.name,
            "偏高" if metric.abnormal_flag == AbnormalFlag.HIGH else "偏低",
            metric.value + (" " + metric.unit if metric.unit else ""),
            metric.reference_text,
        )
        for metric in abnormal
    ]
    report.care_advice = [
        "携带完整报告咨询开单医生或相应专科，由医生结合病史和检查趋势判断。"
    ]
    if abnormal:
        report.care_advice.append(
            "若异常幅度明显、持续存在或伴有不适，建议尽快预约门诊复核。"
        )
    report.care_advice.append(
        "如出现胸痛、呼吸困难、意识异常、剧烈疼痛或症状快速加重，请及时急诊就医。"
    )


class ReportReaderSkill(Skill):
    name = "report_reader"

    async def run(self, context: SkillContext) -> Dict[str, Any]:
        reports = []
        for attachment in context.metadata.get("attachments", []):
            metadata = (
                attachment.get("metadata", {}) if isinstance(attachment, dict) else {}
            )
            ocr = metadata.get("ocr", {})
            if ocr or metadata.get("report"):
                parsed = metadata.get("report") or parse_report_ocr(ocr).model_dump(
                    mode="json"
                )
                reports.append({"file_id": attachment.get("file_id"), "report": parsed})
        if not reports:
            raise ValueError("no structured OCR attachment was provided")
        return {"reports": reports}
