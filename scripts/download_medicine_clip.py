"""Download pretrained Chinese-CLIP assets; reruns resume partial downloads."""

import os
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "30")

from huggingface_hub import snapshot_download

if __name__ == "__main__":
    destination = (
        Path(__file__).resolve().parents[1]
        / "knowledge/models/chinese-clip-vit-base-patch16"
    )
    snapshot_download(
        repo_id="OFA-Sys/chinese-clip-vit-base-patch16",
        local_dir=str(destination),
        allow_patterns=["*.json", "*.txt", "*.safetensors", "pytorch_model.bin"],
        max_workers=2,
    )
    print("Downloaded model to", destination)
