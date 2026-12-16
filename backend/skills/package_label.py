"""Read possible package labels locally, never as a verified drug identity."""

import re

REQUEST = re.compile(r"药盒|药品包装|识别.{0,8}药|什么药|哪种药|药名")
LABEL = re.compile(
    r"([\u4e00-\u9fff]{2,16}?(?:颗粒|胶囊|口服液|注射液|滴眼液|乳膏|片剂|片|散剂|糖浆))"
)


def package_candidates(question, files):
    if not REQUEST.search(question):
        return {}
    candidates = {}
    for file in files:
        meta = file.get("metadata") or {}
        if (
            file.get("status") != "ready"
            or file.get("mime_type") not in {"image/jpeg", "image/png"}
            or meta.get("report")
        ):
            continue
        text = (meta.get("ocr") or {}).get("text") or ""
        text = re.sub(r"药品名称|通用名称|商品名称", " ", text)
        names = list(dict.fromkeys(LABEL.findall(re.sub(r"[ \t]+", "", text))))
        if names:
            candidates[file["file_id"]] = names[:3]
    return candidates
