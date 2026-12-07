#!/usr/bin/env python3
"""Generate user-authorized teaching illustrations; never log response bodies or keys."""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image, UnidentifiedImageError

# Bound memory and downloads even when a gateway returns unexpected content.
MAX_IMAGE_BYTES = 50 * 1024 * 1024
MAX_RESPONSE_BYTES = MAX_IMAGE_BYTES * 4 // 3 + 1024 * 1024
FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}


class TaskError(Exception):
    pass


def checked_url(url: str, *, base: bool = False) -> str:
    parts = urllib.parse.urlsplit(url)
    local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
    if not parts.hostname or (parts.scheme != "https" and not (parts.scheme == "http" and local)):
        raise TaskError("Use an HTTPS service URL; HTTP is allowed only for local testing.")
    if parts.username or parts.password or parts.fragment or (base and parts.query):
        raise TaskError("Service URLs must not contain credentials or fragments; base URLs cannot contain a query.")
    return url.rstrip("/") if base else url


class ApiRedirectPolicy(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        old = urllib.parse.urlsplit(request.full_url)
        new = urllib.parse.urlsplit(newurl)
        if (old.scheme, old.netloc) != (new.scheme, new.netloc):
            raise TaskError("Cross-origin API redirect refused; check the authorized base URL.")
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def get_bytes(request, *, limit: int, timeout: int, api: bool = False) -> bytes:
    opener = urllib.request.build_opener(ApiRedirectPolicy()) if api else urllib.request.build_opener()
    with opener.open(request, timeout=timeout) as response:
        content = response.read(limit + 1)
    if len(content) > limit:
        raise TaskError("Response exceeds the configured image size limit.")
    return content


def decode_image(item: dict, timeout: int) -> bytes:
    encoded = item.get("b64_json")
    if not encoded:
        url = item.get("url")
        if not isinstance(url, str) or not url:
            raise TaskError("Image response has neither b64_json nor url; no new generation request was sent.")
        if url.startswith("data:image/"):
            header, sep, encoded = url.partition(",")
            if not sep or not header.endswith(";base64"):
                raise TaskError("Unsupported image data URL.")
        else:
            # A fresh Request deliberately carries no API Authorization header.
            return get_bytes(urllib.request.Request(checked_url(url)), limit=MAX_IMAGE_BYTES, timeout=timeout)
    if not isinstance(encoded, str) or len(encoded) > MAX_RESPONSE_BYTES:
        raise TaskError("Invalid or oversized base64 image response.")
    try:
        content = base64.b64decode("".join(encoded.split()), validate=True)
    except (ValueError, TypeError) as exc:
        raise TaskError("Invalid base64 image response.") from exc
    if len(content) > MAX_IMAGE_BYTES:
        raise TaskError("Decoded image exceeds the configured size limit.")
    return content


def inspect_image(content: bytes, target: Path) -> dict:
    try:
        with Image.open(io.BytesIO(content)) as image:
            dimensions, image_format = list(image.size), image.format
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise TaskError("Returned content is not a valid supported image.") from exc
    if image_format != FORMATS[target.suffix.lower()]:
        raise TaskError("Returned image format differs from the output extension; inspect the service response before retrying.")
    return {"actual_size": dimensions, "format": image_format, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}


def atomic_write(path: Path, content: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".courseware-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def plan_jobs(source: Path, directory: Path, model: str, replace: bool) -> list:
    if not source.is_file():
        raise TaskError("Jobs file does not exist.")
    plans, seen = [], set()
    for line_number, line in enumerate(source.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            job = json.loads(line)
        except json.JSONDecodeError as exc:
            raise TaskError(f"Invalid JSON on jobs line {line_number}.") from exc
        if not isinstance(job, dict) or set(job) - {"out", "prompt", "size", "quality", "output_format"}:
            raise TaskError(f"Unsupported job fields on line {line_number}.")
        if not isinstance(job.get("out"), str) or not isinstance(job.get("prompt"), str) or not job["prompt"].strip():
            raise TaskError(f"Each job needs out and a nonempty prompt, line {line_number}.")
        target = (directory / job["out"]).resolve()
        if not target.is_relative_to(directory.resolve()) or target.suffix.lower() not in FORMATS:
            raise TaskError(f"Output must be a PNG, JPEG or WEBP inside the output directory, line {line_number}.")
        if str(target) in seen:
            raise TaskError("Duplicate output filename in the jobs plan.")
        seen.add(str(target))
        payload = {k: v for k, v in job.items() if k != "out"}
        for field in ("size", "quality", "output_format"):
            if field in payload and (not isinstance(payload[field], str) or not payload[field]):
                raise TaskError(f"Job field {field} must be a nonempty string, line {line_number}.")
        payload.update(model=model, n=1)
        signature = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        metadata_path = target.with_name(target.name + ".generation.json")
        reused = False
        if target.exists() and not replace:
            try:
                meta = json.loads(metadata_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {}
            if meta.get("request_sha256") != signature or meta.get("sha256") != hashlib.sha256(target.read_bytes()).hexdigest():
                raise TaskError(f"Existing output conflicts with this request on line {line_number}; choose a new name or --replace.")
            inspect_image(target.read_bytes(), target)
            reused = True
        plans.append({"target": target, "metadata": metadata_path, "payload": payload, "signature": signature, "reused": reused})
    if not plans:
        raise TaskError("Jobs plan is empty.")
    return plans


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--base-url", default=os.getenv("COURSEWARE_IMAGE_BASE_URL"))
    parser.add_argument("--model", default=os.getenv("COURSEWARE_IMAGE_MODEL"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--replace", action="store_true")
    # Image generation and signed-link download can each take longer than a minute.
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args(argv)
    try:
        if not args.base_url or not args.model:
            raise TaskError("Provide the authorized base URL and model through arguments or COURSEWARE_IMAGE_* variables.")
        if args.timeout < 1:
            raise TaskError("Timeout must be positive.")
        base = checked_url(args.base_url, base=True)
        plans = plan_jobs(args.jobs, args.out_dir, args.model, args.replace)
        if args.dry_run:
            print(json.dumps({"dry_run": True, "jobs": len(plans), "new_requests": sum(not p["reused"] for p in plans), "model": args.model}))
            return 0
        key = os.getenv("OPENAI_API_KEY")
        if any(not plan["reused"] for plan in plans) and not key:
            raise TaskError("OPENAI_API_KEY is missing; no generation request was sent.")
        results = []
        for plan in plans:
            label = str(plan["target"].relative_to(args.out_dir.resolve()))
            if plan["reused"]:
                results.append({"file": label, "status": "reused"})
                continue
            try:
                request = urllib.request.Request(base + "/images/generations", data=json.dumps(plan["payload"]).encode(), headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"}, method="POST")
                raw = get_bytes(request, limit=MAX_RESPONSE_BYTES, timeout=args.timeout, api=True)
                try:
                    body = json.loads(raw)
                except (ValueError, UnicodeError) as exc:
                    raise TaskError("Generation response is not JSON; inspect the service without automatically regenerating.") from exc
                data = body.get("data") if isinstance(body, dict) else None
                if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
                    raise TaskError("Expected one image in data; no automatic retry was made.")
                content = decode_image(data[0], args.timeout)
                metadata = inspect_image(content, plan["target"])
                metadata.update(model=args.model, request_sha256=plan["signature"], requested_size=plan["payload"].get("size"), status="saved")
                atomic_write(plan["target"], content)
                atomic_write(plan["metadata"], json.dumps(metadata, ensure_ascii=False, indent=2).encode())
                results.append({"file": label, "status": "saved", "actual_size": metadata["actual_size"]})
            except urllib.error.HTTPError as exc:
                results.append({"file": label, "status": "failed", "error": f"HTTP {exc.code}; no automatic generation retry."})
            except (urllib.error.URLError, TimeoutError):
                results.append({"file": label, "status": "failed", "error": "Network failure; successful prior files are preserved. No automatic generation retry."})
            except TaskError as exc:
                results.append({"file": label, "status": "failed", "error": str(exc)})
            except OSError:
                results.append({"file": label, "status": "failed", "error": "A request or file operation failed; inspect current files before making a new paid request."})
        print(json.dumps({"results": results}, ensure_ascii=False))
        return int(any(item["status"] == "failed" for item in results))
    except (TaskError, OSError) as exc:
        message = str(exc) if isinstance(exc, TaskError) else "Cannot read or write task files; no automatic generation retry."
        print(json.dumps({"error": message}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
