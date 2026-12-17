#!/usr/bin/env python3
"""从同目录 fixture.png 构造三家真实图片请求；只生成文件，不联网。"""
from pathlib import Path
import base64, json
root = Path(__file__).resolve().parent
encoded = base64.b64encode((root / "fixture.png").read_bytes()).decode("ascii")
data_url = "data:image/png;base64," + encoded
q = {"type":"choice", "instructions":"图中主要的实心色块是什么颜色？",
     "criteria":{"red":"红色", "blue":"蓝色", "green":"绿色"}}
requests = {
 "jev.image.request.json": {
   "model":"jev-1.14.0", "state":{"photo":"asset_9b7b2940_fixture"},
   "assets":{"asset_9b7b2940_fixture":{"type":"image","format":"png","data_base64":encoded}},
   "questions":{"color":q}},
 "openai.image.request.json": {
   "model":"gpt-6-luna", "input":[{"role":"user","content":[
     {"type":"input_image","image_url":data_url,"detail":"auto"}]}],
   "questions":[{"name":"color","type":"choice","instructions":q["instructions"],
     "choices":[{"value":k,"description":v} for k,v in q["criteria"].items()]}]},
 "perplexity.image.request.json": {
   "model":"pplx-decider-v1.2", "state":{"photo":{"type":"image_url","image_url":{"url":data_url}}},
   "questions":{"color":q}}
}
for name, body in requests.items():
    (root/name).write_text(json.dumps(body, ensure_ascii=False, indent=2),encoding="utf-8")
    print(root/name)
print("Jev 调用还必须添加 TypeSafe-Danger-Zone-Images: true；本脚本没有发起调用。")
