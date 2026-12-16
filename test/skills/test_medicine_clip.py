import asyncio

from backend.skills.base import SkillContext
from backend.skills.medicine_clip import MedicineCLIPRecognizer
from backend.skills.medicine_reader import MedicineReaderSkill, MedicineRecord
from backend.schemas import TaskSpec, TaskLabel


class Source:
    async def search(self, **kwargs):
        return [
            MedicineRecord(generic_name="测试片", approval_number="国药准字H12345678")
        ]


def test_clip_without_configuration(monkeypatch):
    monkeypatch.delenv("MEDICINE_CLIP_MODEL_PATH", raising=False)
    assert MedicineCLIPRecognizer().recognize(b"")["status"] == "not_configured"


def test_visual_candidate_does_not_confirm_identity(monkeypatch):
    class Recognizer:
        def recognize(self, data):
            return {
                "status": "ranked",
                "candidates": [{"name": "测试片", "similarity": 0.9}],
            }

    monkeypatch.setattr("backend.storage.minio.read_object", lambda uri: b"synthetic")
    context = SkillContext(
        task=TaskSpec(
            task_id="drug", label=TaskLabel.MEDICATION_GUIDANCE, instruction="识别"
        ),
        user_input="帮我识别这个包装",
        metadata={
            "attachments": [
                {
                    "file_id": "f1",
                    "status": "ready",
                    "mime_type": "image/png",
                    "storage_uri": "minio://test/image",
                }
            ]
        },
    )
    result = asyncio.run(MedicineReaderSkill(Source(), Recognizer()).run(context))
    assert result["identity_status"] == "unconfirmed"
    assert "测试片" in result["clarification"]
    assert result["contraindications"] == []


def test_conflicting_approval_is_not_confirmed():
    context = SkillContext(
        task=TaskSpec(
            task_id="drug", label=TaskLabel.MEDICATION_GUIDANCE, instruction="核验"
        ),
        user_input="国药准字H87654321",
    )
    result = asyncio.run(MedicineReaderSkill(Source()).run(context))
    assert result["identity_status"] == "unconfirmed"
