"""Chinese-CLIP candidate ranking; visual similarity never confirms identity."""

import io
import json
import os
from functools import lru_cache
from threading import Lock

_LOCK = Lock()


@lru_cache(maxsize=1)
def load_model(model_path, device):
    from transformers import ChineseCLIPModel, ChineseCLIPProcessor

    return (
        ChineseCLIPModel.from_pretrained(model_path, local_files_only=True)
        .to(device)
        .eval(),
        ChineseCLIPProcessor.from_pretrained(model_path, local_files_only=True),
    )


class MedicineCLIPRecognizer:
    def recognize(self, image_bytes):
        path = os.getenv("MEDICINE_CLIP_CATALOG", "")
        model_path = os.getenv("MEDICINE_CLIP_MODEL_PATH", "")
        if not path or not model_path:
            return {"status": "not_configured", "candidates": []}
        import torch
        from PIL import Image

        with open(path, encoding="utf-8") as handle:
            rows = json.load(handle)
        if not isinstance(rows, list) or not 1 <= len(rows) <= 2000:
            raise ValueError("Medicine CLIP catalog must contain 1..2000 entries")
        if any(not isinstance(r, dict) or not r.get("name") for r in rows):
            raise ValueError("Each catalog entry requires a name")
        device = os.getenv("MEDICINE_CLIP_DEVICE", "cpu")
        with _LOCK:
            model, processor = load_model(model_path, device)
            with Image.open(io.BytesIO(image_bytes)) as original:
                image = original.convert("RGB")
            with torch.inference_mode():
                inputs = processor(images=image, return_tensors="pt").to(device)
                image_features = model.get_image_features(**inputs)
                image_features /= image_features.norm(dim=-1, keepdim=True)
                scores = []
                for start in range(0, len(rows), 32):
                    batch = rows[start : start + 32]
                    inputs = processor(
                        text=[
                            r.get("description") or "药品包装：" + r["name"]
                            for r in batch
                        ],
                        padding=True,
                        truncation=True,
                        return_tensors="pt",
                    ).to(device)
                    features = model.get_text_features(**inputs)
                    features /= features.norm(dim=-1, keepdim=True)
                    scores.extend((image_features @ features.T)[0].cpu().tolist())
        ranked = sorted(zip(rows, scores), key=lambda pair: pair[1], reverse=True)[:5]
        return {
            "status": "ranked",
            "score_type": "cosine_similarity_not_probability",
            "candidates": [
                {"name": row["name"], "similarity": float(score)}
                for row, score in ranked
            ],
            "requires_confirmation": True,
        }
