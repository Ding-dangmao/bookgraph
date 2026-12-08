#!/usr/bin/env python3
"""临时：检查 Ollama qwen3.5 视觉模型是否正常（文本 + 图像 + JSON 可用性）。"""

from __future__ import annotations

import base64
import io
import json
import time

from backend.adapters.vlm import get_vlm_client
from backend.core.config import get_settings
from backend.services.vision_annotate import _parse_json_object


def make_chart_png() -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (480, 260), "white")
    d = ImageDraw.Draw(img)
    d.text((20, 10), "Fig 3-1 IPv4 address family", fill="black")
    d.rectangle([40, 60, 440, 220], outline="black", width=3)
    d.line([60, 200, 150, 120, 250, 160, 340, 90, 420, 130], fill="red", width=4)
    d.text((60, 230), "epoch -> accuracy", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


SYSTEM = (
    "你是教材插图理解助手。根据图片输出严格 JSON，不要 Markdown 围栏，不要解释。\n"
    '{"fig_type":"line_chart|diagram|photo|other",'
    '"summary":"一句话说明图在表达什么",'
    '"entities":[{"name":"实体名","type":"concept"}]}'
)


def main() -> int:
    s = get_settings()
    print("== settings ==")
    print("base_url:", s.vision_base_url)
    print("batch_model:", s.vision_batch_model, "complex:", s.vision_complex_model)

    c = get_vlm_client()
    print("\n== /models ==")
    print(c.list_models())

    png = make_chart_png()
    b64len = len(base64.b64encode(png))
    print(f"\n== image: {len(png)} bytes (b64 {b64len}) ==")

    for tag, kwargs in (
        ("text-only", {"system": "只输出JSON。", "user_text": '输出 {"ok":true}'}),
        ("vision", {"system": SYSTEM, "user_text": "这是什么图？输出JSON。"}),
    ):
        t0 = time.time()
        try:
            r = c.chat(
                model=s.vision_batch_model,
                image_bytes=png if tag == "vision" else None,
                image_mime="image/png",
                max_tokens=700,
                **kwargs,
            )
            dt = time.time() - t0
            print(f"\n-- {tag}: OK in {dt:.1f}s model={r.model}")
            print("   content:", (r.content or "")[:400].replace("\n", " | "))
            print("   parsed :", json.dumps(_parse_json_object(r.content), ensure_ascii=False)[:400])
        except Exception as exc:  # noqa: BLE001
            print(f"\n-- {tag}: FAIL in {time.time() - t0:.1f}s -> {type(exc).__name__}: {str(exc)[:500]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
