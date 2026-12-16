"""Conservative medicine identity and safety checks backed by authoritative data."""

import asyncio
import os
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import httpx

from .base import Skill, SkillContext

NMPA_PUBLIC_LOOKUP_URL = (
    "https://app.gjzwfw.gov.cn/jmopen/webapp/html5/datasearchgcypApp/"
    "index.html?locale=zh_CN"
)
APPROVAL_RE = re.compile(r"国药准字\s*[HZSBT]\s*\d{8}", re.IGNORECASE)
SEVERE_ADVERSE_TERMS = (
    "呼吸困难",
    "喉头水肿",
    "嘴唇肿",
    "面部肿胀",
    "意识不清",
    "昏厥",
    "抽搐",
    "大面积皮疹",
    "剥脱",
    "黑便",
    "呕血",
    "严重胸痛",
)


def normalize_approval_number(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).upper()


@dataclass
class MedicineRecord:
    generic_name: str
    approval_number: str
    manufacturer: str = ""
    dosage_form: str = ""
    specification: str = ""
    contraindications: List[str] = field(default_factory=list)
    interactions: List[str] = field(default_factory=list)
    severe_adverse_reactions: List[str] = field(default_factory=list)
    source_url: str = NMPA_PUBLIC_LOOKUP_URL
    source_name: str = "国家药品监督管理局药品查询"


class MedicineDataSource(ABC):
    @abstractmethod
    async def search(
        self, approval_number: str = "", name: str = ""
    ) -> List[MedicineRecord]:
        """Return authoritative records; an empty list means not confirmed."""


class NMPAMedicineDataSource(MedicineDataSource):
    """Adapter for an authorized NMPA/institutional mirror API.

    The public NMPA search UI requires interactive verification, so deployments
    must configure NMPA_DRUG_API_URL to an approved machine-readable endpoint.
    An unconfigured adapter safely returns no identity instead of scraping or
    inventing a match.
    """

    def __init__(self, api_url: Optional[str] = None, api_token: Optional[str] = None):
        self.api_url = api_url or os.getenv("NMPA_DRUG_API_URL", "")
        self.api_token = api_token or os.getenv("NMPA_DRUG_API_TOKEN", "")

    async def search(
        self, approval_number: str = "", name: str = ""
    ) -> List[MedicineRecord]:
        if not self.api_url:
            return []
        headers = {"Accept": "application/json"}
        if self.api_token:
            headers["Authorization"] = "Bearer %s" % self.api_token
        async with httpx.AsyncClient(timeout=12.0) as client:
            response = await client.get(
                self.api_url,
                params={"approval_number": approval_number, "name": name},
                headers=headers,
            )
            response.raise_for_status()
            payload = response.json()
        rows = (
            payload.get("results", payload.get("data", payload))
            if isinstance(payload, dict)
            else payload
        )
        if isinstance(rows, dict):
            rows = rows.get("list", [])
        if not isinstance(rows, list):
            return []
        return [self._record(row) for row in rows if isinstance(row, dict)]

    @staticmethod
    def _record(row: Dict[str, Any]) -> MedicineRecord:
        def values(key: str) -> List[str]:
            value = row.get(key, [])
            if value is None:
                return []
            if isinstance(value, str):
                return [
                    item.strip() for item in re.split(r"[；;\n]", value) if item.strip()
                ]
            return [str(item).strip() for item in value if str(item).strip()]

        return MedicineRecord(
            generic_name=str(row.get("generic_name") or row.get("yptymc") or ""),
            approval_number=normalize_approval_number(
                row.get("approval_number") or row.get("yppzwh") or ""
            ),
            manufacturer=str(row.get("manufacturer") or row.get("ypscqymc") or ""),
            dosage_form=str(row.get("dosage_form") or row.get("jx") or ""),
            specification=str(row.get("specification") or row.get("gg") or ""),
            contraindications=values("contraindications"),
            interactions=values("interactions"),
            severe_adverse_reactions=values("severe_adverse_reactions"),
            source_url=str(row.get("source_url") or NMPA_PUBLIC_LOOKUP_URL),
            source_name=str(row.get("source_name") or "国家药品监督管理局药品查询"),
        )


def extract_medicine_identity(text: str) -> Dict[str, str]:
    match = APPROVAL_RE.search(text or "")
    approval = normalize_approval_number(match.group(0)) if match else ""
    # Name extraction is deliberately conservative; source search may still use
    # the complete short user phrase when no approval number is visible.
    name_match = re.search(
        r"([\u4e00-\u9fffA-Za-z]{2,24}(?:片|胶囊|颗粒|口服液|注射液|滴眼液|乳膏|药))",
        text or "",
    )
    return {
        "approval_number": approval,
        "name": name_match.group(1) if name_match else "",
    }


class MedicineReaderSkill(Skill):
    name = "medicine_reader"

    def __init__(
        self, data_source: Optional[MedicineDataSource] = None, recognizer=None
    ):
        self.data_source = data_source or NMPAMedicineDataSource()
        from .medicine_clip import MedicineCLIPRecognizer

        self.recognizer = recognizer or MedicineCLIPRecognizer()

    async def run(self, context: SkillContext) -> Dict[str, Any]:
        attachment_text = "\n".join(
            ((item.get("metadata") or {}).get("ocr") or {}).get("text", "")
            for item in context.metadata.get("attachments", [])
            if isinstance(item, dict)
        )
        text = "%s\n%s" % (context.user_input, attachment_text)
        identity = extract_medicine_identity(text)
        labels = context.metadata.get("package_labels") or {}
        # Never submit unconfirmed OCR strings to an external registry.
        if labels and not identity["approval_number"]:
            identity["name"] = ""
        visual_results = []
        from backend.storage.minio import read_object

        for attachment in context.metadata.get("attachments", []):
            if not attachment.get("mime_type", "").startswith("image/"):
                continue
            if attachment.get("status") != "ready":
                continue
            try:
                if (
                    not os.getenv("MEDICINE_CLIP_MODEL_PATH")
                    and self.recognizer.__class__.__name__ == "MedicineCLIPRecognizer"
                ):
                    visual = {"status": "not_configured", "candidates": []}
                else:
                    data = await asyncio.to_thread(
                        read_object, attachment["storage_uri"]
                    )
                    visual = await asyncio.to_thread(self.recognizer.recognize, data)
            except Exception:
                visual = {"status": "unavailable", "candidates": []}
            visual_results.append({"file_id": attachment.get("file_id"), **visual})
        # Only independently extracted text can establish a registry match.
        records = (
            await self.data_source.search(**identity) if any(identity.values()) else []
        )
        approval = identity["approval_number"]
        exact = [
            item
            for item in records
            if approval and normalize_approval_number(item.approval_number) == approval
        ]
        candidates = exact if approval else records
        unique_keys = {
            (item.approval_number, item.generic_name, item.manufacturer)
            for item in candidates
        }
        confirmed = len(unique_keys) == 1 and bool(candidates)
        severe_terms = [term for term in SEVERE_ADVERSE_TERMS if term in text]

        if not confirmed:
            visual_names = list(
                dict.fromkeys(
                    candidate["name"]
                    for result in visual_results
                    for candidate in result.get("candidates", [])
                )
            )[:5]
            visual_hint = (
                "图片相似候选："
                + "、".join(visual_names)
                + "。这些仅是视觉候选，不能确认药品身份。"
                if visual_names
                else ""
            )
            return {
                "identity_status": "unconfirmed",
                "package_labels": labels,
                "visual_recognition": visual_results,
                "approval_number": approval or None,
                "query_name": identity["name"] or None,
                "candidates": [self._public_record(item) for item in candidates[:8]],
                "needs_clarification": True,
                "clarification": visual_hint
                + (
                    "找到多个可能药品，请提供包装上的完整批准文号、通用名、规格和生产企业。"
                    if candidates
                    else "无法从权威数据确认该药品。请提供清晰包装照片或完整批准文号，并通过国家药监局官方入口核验。"
                ),
                "official_lookup_url": NMPA_PUBLIC_LOOKUP_URL,
                "severe_adverse_reaction": bool(severe_terms),
                "urgent_advice": self._urgent_advice(severe_terms),
                "contraindications": [],
                "interactions": [],
            }

        record = candidates[0]
        return {
            "identity_status": "confirmed",
            "visual_recognition": visual_results,
            "medicine": self._public_record(record),
            "contraindications": record.contraindications,
            "interactions": record.interactions,
            "interaction_notice": (
                "相互作用信息仅对应已确认药品说明书；仍需由医生或药师结合全部用药核对。"
            ),
            "severe_adverse_reaction": bool(severe_terms),
            "matched_severe_terms": severe_terms,
            "urgent_advice": self._urgent_advice(severe_terms),
            "official_lookup_url": record.source_url,
        }

    @staticmethod
    def _public_record(record: MedicineRecord) -> Dict[str, Any]:
        return {
            "generic_name": record.generic_name,
            "approval_number": record.approval_number,
            "manufacturer": record.manufacturer,
            "dosage_form": record.dosage_form,
            "specification": record.specification,
            "source_name": record.source_name,
            "source_url": record.source_url,
        }

    @staticmethod
    def _urgent_advice(terms: List[str]) -> Optional[str]:
        if not terms:
            return None
        return (
            "出现可能的严重药物不良反应信号（%s）。请立即停下自行加量或再次服用，"
            "尽快联系急救或前往急诊，并携带药品包装；不要自行催吐。" % "、".join(terms)
        )
