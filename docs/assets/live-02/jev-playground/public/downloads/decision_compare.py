#!/usr/bin/env python3
"""四家官方 API 同题调用。默认只预览；加 --execute 才发起付费请求。
Python 3.10+，仅标准库。请求来自同目录的 *.request.json。
不自动重试，以免网络超时后重复计费；按原样保存响应供契约核验。
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

HERE = Path(__file__).resolve().parent
PROVIDERS = ("jev", "openai", "microsoft", "perplexity")
ENDPOINTS = {
    "jev": "https://api.typesafe.ai/v1/systemone",
    "openai": "https://api.openai.com/v1/decisions",
    "perplexity": "https://api.perplexity.ai/v1/decisions",
}
KEYS = {"jev": "TYPESAFE_API_KEY", "openai": "OPENAI_API_KEY",
        "perplexity": "PERPLEXITY_API_KEY"}
SAFE_HEADERS = {"content-type", "retry-after", "x-request-id", "request-id",
                "apim-request-id", "x-ms-request-id", "x-ratelimit-limit",
                "x-ratelimit-remaining", "x-ratelimit-used", "x-ratelimit-reset"}

class NoRedirect(HTTPRedirectHandler):
    """凭证绝不跟随 HTTP 重定向到其他主机。"""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"缺少环境变量 {name}")
    return value

def endpoint_for(provider: str, execute: bool) -> str:
    if provider != "microsoft":
        return ENDPOINTS[provider]
    root = os.environ.get("FOUNDRY_RESOURCE_ENDPOINT", "").strip().rstrip("/")
    if not root and not execute:
        return "https://YOUR_RESOURCE.services.ai.azure.com/providers/microsoft/v1/systemone"
    if not root:
        raise ValueError("缺少 FOUNDRY_RESOURCE_ENDPOINT")
    parsed = urlsplit(root)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Foundry 资源必须是没有内嵌凭证的 HTTPS URL")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("请使用 Foundry 资源根端点，不含 /api/projects 或 /openai 等路径")
    return root + "/providers/microsoft/v1/systemone"

def headers_for(provider: str, execute: bool) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if provider == "microsoft":
        token = os.environ.get("AZURE_ENTRA_TOKEN", "").strip()
        if token:
            headers["Authorization"] = "Bearer " + (token if execute else "<redacted>")
        else:
            headers["api-key"] = required("AZURE_API_KEY") if execute else "<redacted>"
    else:
        headers["Authorization"] = "Bearer " + (required(KEYS[provider]) if execute else "<redacted>")
    return headers

def load_payload(provider: str, request_file: Path | None, model: str | None,
                 execute: bool) -> dict:
    path = request_file or HERE / f"{provider}.request.json"
    with path.open(encoding="utf-8") as f:
        payload = json.load(f)
    if not isinstance(payload, dict):
        raise ValueError("请求根必须是 JSON object")
    if provider == "microsoft":
        dep = model or os.environ.get("DEPLOYMENT_NAME")
        if not dep and execute and payload.get("model") == "YOUR_DEPLOYMENT_NAME":
            raise ValueError("请设置 DEPLOYMENT_NAME，或在请求文件中写入真实部署名称")
        if dep:
            payload["model"] = dep
    elif model:
        payload["model"] = model
    # allow_nan=False 明确禁止 NaN / Infinity；服务端还有各自的完整校验。
    json.dumps(payload, ensure_ascii=False, allow_nan=False)
    return payload

def normalize(provider: str, payload: dict, response: object) -> list[dict]:
    """仅归一化可观察结果；不统一 confidence 公式，不丢弃 typed value。"""
    if not isinstance(response, dict):
        raise ValueError("成功响应不是 JSON object")
    answers = response.get("answers")
    if provider == "openai":
        if not isinstance(answers, list) or len(answers) != len(payload["questions"]):
            raise ValueError("OpenAI 答案数量/容器与请求不一致")
        items = [(payload["questions"][i].get("name") or f"question:{i}", a)
                 for i, a in enumerate(answers)]
    else:
        if not isinstance(answers, dict):
            raise ValueError("answers 应为对象")
        if set(answers) != set(payload["questions"]):
            raise ValueError("响应问题集合与请求不一致")
        items = list(answers.items())
    out = []
    for qid, ans in items:
        if not isinstance(ans, dict):
            raise ValueError(f"问题 {qid} 的答案不是对象")
        kind = ans.get("type")
        if kind not in {"noul", "predicate", "choice", "score", "refusal", "box"}:
            raise ValueError(f"未识别的答案类型 {kind!r}；保留原始响应排查")
        value = (ans.get("noul") if kind == "noul" else
                 ans.get("probability") if kind == "predicate" else
                 ans.get("choice") if kind == "choice" else
                 ans.get("score") if kind == "score" else
                 ans.get("box") if kind == "box" else None)
        out.append({"question_id": qid, "provider": provider, "type": kind,
                    "value": value, "vendor_confidence": ans.get("confidence"),
                    "raw_answer": ans})
    return out

def call(provider: str, args: argparse.Namespace) -> bool:
    url = endpoint_for(provider, args.execute)
    payload = load_payload(provider, args.request, args.model, args.execute)
    headers = headers_for(provider, args.execute)
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    fingerprint = hashlib.sha256(data).hexdigest()
    if not args.execute:
        print(json.dumps({"provider": provider, "mode": "dry-run", "url": url,
                          "headers": headers, "request_sha256": fingerprint,
                          "body": payload}, ensure_ascii=False, indent=2))
        return True
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    folder = args.output / f"{stamp}-{provider}"
    folder.mkdir(parents=True, exist_ok=False)
    # 示例业务数据可公开；改成真实工单时，应先脱敏并配置安全的日志目录。
    (folder / "request.json").write_bytes(data)
    req = Request(url, data=data, headers=headers, method="POST")
    started = time.perf_counter()
    try:
        try:
            with build_opener(NoRedirect()).open(req, timeout=args.timeout) as r:
                status, response_headers, raw = r.status, r.headers, r.read()
        except HTTPError as e:
            status, response_headers, raw = e.code, e.headers, e.read()
    except (URLError, TimeoutError, OSError) as exc:
        meta = {"provider": provider, "url": url, "request_sha256": fingerprint,
                "network_error": str(exc), "elapsed_seconds": time.perf_counter()-started}
        (folder / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
        print(f"{provider}: 网络失败；请求是否已被服务端处理未知。日志：{folder}", file=sys.stderr)
        return False
    meta = {"provider": provider, "url": url, "status": status,
            "requested_model": payload.get("model"), "request_sha256": fingerprint,
            "elapsed_seconds": time.perf_counter()-started,
            "response_headers": {k.lower(): v for k, v in response_headers.items()
                                 if k.lower() in SAFE_HEADERS}}
    (folder / "response.body").write_bytes(raw)
    try:
        parsed = json.loads(raw)
    except (ValueError, UnicodeError):
        parsed = None  # 504 可为 HTML，404/405 可为空，不能无条件 JSON decode。
    if isinstance(parsed, dict):
        meta["returned_model"] = parsed.get("model")
        meta["usage"] = parsed.get("usage")
    ok = 200 <= status < 300
    if ok:
        try:
            result = normalize(provider, payload, parsed)
            (folder / "normalized.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
        except (ValueError, KeyError, TypeError) as exc:
            ok = False
            meta["contract_error"] = str(exc)
    (folder / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    print(f"{provider}: HTTP {status}; elapsed={meta['elapsed_seconds']:.3f}s; 日志：{folder}")
    return ok

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--provider", choices=(*PROVIDERS, "all"), required=True)
    ap.add_argument("--execute", action="store_true", help="实际请求 API 并可能产生费用；默认不联网")
    ap.add_argument("--request", type=Path, help="自定义请求 JSON；不可与 all 同用")
    ap.add_argument("--model", help="覆盖模型或微软 deployment；不可与 all 同用")
    ap.add_argument("--timeout", type=float, default=90)
    ap.add_argument("--output", type=Path, default=Path("runs"))
    args = ap.parse_args()
    if args.timeout <= 0:
        ap.error("timeout 必须大于 0")
    if args.provider == "all" and (args.request or args.model):
        ap.error("--request / --model 只用于单一 provider")
    success = True
    for provider in PROVIDERS if args.provider == "all" else (args.provider,):
        try:
            success = call(provider, args) and success
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            print(f"{provider}: {exc}", file=sys.stderr)
            success = False
    return 0 if success else 1

if __name__ == "__main__":
    raise SystemExit(main())
