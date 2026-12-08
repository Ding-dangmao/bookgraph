"""MinerU HTTP adapter.

Supports the installed MinerU 4.0.x contract:
create upload → PUT content → complete → create parse job → poll → download ZIP.

Also keeps URL host rewriting so container networking works when MinerU returns localhost URLs.
"""

from __future__ import annotations

import mimetypes
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx

from backend.core.config import get_settings


class MinerUError(RuntimeError):
    """Raised when MinerU API interaction fails."""


@dataclass
class MinerUParseResult:
    mineru_task_id: str
    file_id: str | None
    status: str
    zip_bytes: bytes
    engine_version: str | None
    tier: str | None
    files_meta: dict[str, Any]
    raw_task: dict[str, Any]


class MinerUClient(ABC):
    @abstractmethod
    def parse(self, file_path: Path, *, options: dict[str, Any] | None = None) -> MinerUParseResult:
        """Parse a document and return a ZIP (or zip-like packaged) result."""

    @abstractmethod
    def health(self) -> bool:
        """Return True if MinerU service is reachable."""

    @abstractmethod
    def cancel(self, mineru_task_id: str) -> dict[str, Any]:
        """Cancel an in-flight MinerU job/task."""


class HttpMinerUClient(MinerUClient):
    def __init__(self) -> None:
        self.settings = get_settings()
        self.base_url = self.settings.mineru_api_url.rstrip("/")

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {"Accept": "application/json"}
        if self.settings.mineru_api_key:
            headers["Authorization"] = f"Bearer {self.settings.mineru_api_key}"
        return headers

    def _rewrite_url(self, url: str) -> str:
        parsed = urlparse(url)
        base = urlparse(self.base_url)
        if parsed.hostname in {"127.0.0.1", "localhost", "0.0.0.0"}:
            rewritten = parsed._replace(
                scheme=base.scheme or "http",
                netloc=base.netloc,
            )
            return urlunparse(rewritten)
        if url.startswith("/"):
            return f"{self.base_url}{url}"
        return url

    def _timeout(self) -> httpx.Timeout:
        # Large ZIPs (hundreds of pages) need long read windows.
        read_sec = float(self.settings.mineru_download_timeout_sec)
        return httpx.Timeout(60.0, connect=30.0, write=600.0, read=read_sec)

    def health(self) -> bool:
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get(f"{self.base_url}/v1/health", headers=self._headers())
                return resp.status_code == 200
        except Exception:
            return False

    def list_tiers(self) -> list[str]:
        """Return tier ids exposed by this MinerU server (often flash-only)."""
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get(f"{self.base_url}/v1/tiers", headers=self._headers())
                if resp.status_code >= 400:
                    return []
                payload = resp.json() if resp.content else {}
                rows = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(rows, list):
                    return []
                out: list[str] = []
                for row in rows:
                    if isinstance(row, dict) and row.get("id"):
                        out.append(str(row["id"]).lower())
                    elif isinstance(row, str):
                        out.append(row.lower())
                return out
        except Exception:
            return []

    def cancel(self, mineru_task_id: str) -> dict[str, Any]:
        with httpx.Client(timeout=30.0) as client:
            # 4.0.x jobs API
            resp = client.delete(
                f"{self.base_url}/v1/parse/jobs/{mineru_task_id}",
                headers=self._headers(),
            )
            if resp.status_code >= 400:
                # fallback tasks cancel if present
                resp = client.post(
                    f"{self.base_url}/v1/tasks/{mineru_task_id}/cancel",
                    headers=self._headers(),
                )
            if resp.status_code >= 400:
                raise MinerUError(f"cancel failed: {resp.status_code} {resp.text}")
            return resp.json() if resp.content else {"status": "canceled"}

    def _download_zip(self, client: httpx.Client, zip_file_id: str) -> bytes:
        """Stream ZIP to a temp file then read once — large books can exceed 500MB."""
        import tempfile
        from pathlib import Path as _Path

        url = f"{self.base_url}/v1/files/{zip_file_id}/content"
        retries = max(1, self.settings.mineru_download_retries)
        last_err: Exception | None = None
        for attempt in range(1, retries + 1):
            tmp_path: _Path | None = None
            total = 0
            try:
                with tempfile.NamedTemporaryFile(prefix="mineru_zip_", suffix=".zip", delete=False) as tmp:
                    tmp_path = _Path(tmp.name)
                    with client.stream("GET", url, headers=self._headers()) as resp:
                        if resp.status_code >= 300:
                            body = resp.read()
                            text = body[:500].decode("utf-8", errors="replace")
                            raise MinerUError(
                                f"download zip failed: {resp.status_code} {text}"
                            )
                        for chunk in resp.iter_bytes(chunk_size=1024 * 1024):
                            if not chunk:
                                continue
                            tmp.write(chunk)
                            total += len(chunk)
                    tmp.flush()
                if total == 0:
                    raise MinerUError("download zip returned empty body")
                data = tmp_path.read_bytes()
                return data
            except MinerUError:
                raise
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if attempt >= retries:
                    break
                time.sleep(min(3 * attempt, 12))
            finally:
                if tmp_path is not None:
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except Exception:
                        pass
        raise MinerUError(
            f"download zip disconnected after {retries} attempts: {last_err}"
        )

    def parse(self, file_path: Path, *, options: dict[str, Any] | None = None) -> MinerUParseResult:
        options = options or {}
        path = Path(file_path)
        if not path.is_file():
            raise MinerUError(f"file not found: {path}")

        data = path.read_bytes()
        file_name = path.name.replace("\\", "_").replace("/", "_").replace(":", "_")
        mime = mimetypes.guess_type(file_name)[0] or "application/octet-stream"
        if file_name.lower().endswith(".pdf"):
            mime = "application/pdf"
        elif file_name.lower().endswith(".epub"):
            mime = "application/epub+zip"

        tier = options.get("tier") or self.settings.mineru_tier
        ocr_mode = options.get("ocr_mode") or self.settings.mineru_ocr_mode
        page_range = options.get("page_range") or None
        sha256sum = options.get("sha256sum")

        with httpx.Client(timeout=self._timeout()) as client:
            upload_body: dict[str, Any] = {
                "filename": file_name,
                "bytes": len(data),
                "mime_type": mime,
            }
            if sha256sum:
                upload_body["sha256sum"] = sha256sum

            create_up = client.post(
                f"{self.base_url}/v1/uploads",
                headers={**self._headers(), "Content-Type": "application/json"},
                json=upload_body,
            )
            if create_up.status_code >= 400:
                raise MinerUError(f"create upload failed: {create_up.status_code} {create_up.text}")
            upload = create_up.json()
            upload_id = upload.get("id")
            if not upload_id:
                raise MinerUError(f"missing upload id: {upload}")

            # SHA cache hit: upload may already be completed with a file object.
            file_id = None
            cached_file = upload.get("file") if isinstance(upload.get("file"), dict) else None
            if upload.get("status") in {"completed", "complete"} and cached_file:
                file_id = cached_file.get("id")
            elif not upload.get("upload_url") and cached_file:
                file_id = cached_file.get("id")

            if not file_id:
                upload_url = upload.get("upload_url")
                if not upload_url:
                    raise MinerUError(f"missing upload_url for pending upload: {upload}")
                upload_url = self._rewrite_url(upload_url)
                upload_headers = dict(upload.get("upload_headers") or {})
                upload_headers.setdefault("Content-Type", mime)
                put = client.put(upload_url, content=data, headers=upload_headers)
                if put.status_code >= 300:
                    raise MinerUError(f"upload put failed: {put.status_code} {put.text}")

                complete_body: dict[str, Any] = {}
                if sha256sum:
                    complete_body["sha256sum"] = sha256sum
                complete = client.post(
                    f"{self.base_url}/v1/uploads/{upload_id}/complete",
                    headers={**self._headers(), "Content-Type": "application/json"},
                    json=complete_body,
                )
                if complete.status_code >= 400:
                    raise MinerUError(
                        f"upload complete failed: {complete.status_code} {complete.text}"
                    )
                completed = complete.json()
                file_obj = completed.get("file") if isinstance(completed.get("file"), dict) else {}
                file_id = file_obj.get("id") or completed.get("file_id")

            if not file_id:
                raise MinerUError(f"missing file_id after upload: {upload}")

            file_entry: dict[str, Any] = {
                "source": {"type": "file_id", "file_id": file_id},
            }
            if page_range:
                file_entry["page_range"] = page_range

            # Prefer requested tier; if server rejects (flash-only kits), fall back.
            from backend.services.code_preserve import pick_available_tier, preferred_code_preserve_tiers

            available = self.list_tiers()
            tier = pick_available_tier(str(tier) if tier else None, available)
            tried: list[str] = []
            create_job = None
            job = None
            for candidate in [tier, *preferred_code_preserve_tiers(), "flash"]:
                cand = (candidate or "").strip().lower()
                if not cand or cand in tried:
                    continue
                if available and cand not in available:
                    continue
                tried.append(cand)
                job_body: dict[str, Any] = {
                    "files": [file_entry],
                    "tier": cand,
                    "ocr_mode": ocr_mode,
                    "output_formats": ["markdown", "middle_json", "structured_content", "zip"],
                }
                create_job = client.post(
                    f"{self.base_url}/v1/parse/jobs",
                    headers={**self._headers(), "Content-Type": "application/json"},
                    json=job_body,
                )
                if create_job.status_code in {200, 202}:
                    tier = cand
                    job = create_job.json()
                    break
                # Retry only for "tier not available" style errors.
                body_text = create_job.text or ""
                if "not available" not in body_text.lower() and "tier" not in body_text.lower():
                    raise MinerUError(
                        f"create job failed: {create_job.status_code} {body_text}"
                    )
            if create_job is None or job is None or create_job.status_code not in {200, 202}:
                detail = create_job.text if create_job is not None else "no tier candidates"
                raise MinerUError(
                    f"create job failed after tiers {tried}: "
                    f"{getattr(create_job, 'status_code', '?')} {detail}"
                )
            job_id = job.get("job_id")
            if not job_id:
                raise MinerUError(f"missing job_id: {job}")

            detail = self._poll_job(client, job_id)
            status = detail.get("status")
            if status not in {"completed", "partial"}:
                raise MinerUError(f"mineru job ended with status={status}: {detail}")

            files = detail.get("files") or []
            target = None
            for item in files:
                if item.get("file_id") == file_id:
                    target = item
                    break
            if target is None and files:
                target = files[0]
            if not target:
                raise MinerUError(f"no file result in job: {detail}")

            output_files = target.get("output_files") or {}
            zip_ref = output_files.get("zip") or {}
            zip_file_id = zip_ref.get("file_id")
            if not zip_file_id:
                raise MinerUError(f"no zip output in job result: {target}")

            zip_bytes = self._download_zip(client, str(zip_file_id))

            parse_info = target.get("parse") or {}
            return MinerUParseResult(
                mineru_task_id=job_id,
                file_id=file_id,
                status=status,
                zip_bytes=zip_bytes,
                engine_version=parse_info.get("parser_version"),
                tier=detail.get("tier") or tier,
                files_meta=target,
                raw_task=detail,
            )

    def _poll_job(self, client: httpx.Client, job_id: str) -> dict[str, Any]:
        interval = self.settings.mineru_poll_interval_sec
        max_polls = self.settings.mineru_poll_max
        deadline = time.time() + self.settings.mineru_parse_timeout_sec
        last: dict[str, Any] = {}
        transient_streak = 0
        for _ in range(max_polls):
            if time.time() > deadline:
                raise MinerUError(f"poll timeout for job {job_id}")
            try:
                resp = client.get(
                    f"{self.base_url}/v1/parse/jobs/{job_id}",
                    headers=self._headers(),
                )
                if resp.status_code >= 400:
                    raise MinerUError(f"poll failed: {resp.status_code} {resp.text}")
                last = resp.json()
                transient_streak = 0
            except MinerUError:
                raise
            except Exception as exc:  # noqa: BLE001
                # Packaging huge ZIPs often resets idle connections; keep polling.
                transient_streak += 1
                if transient_streak >= 8:
                    raise MinerUError(f"poll disconnected repeatedly: {exc}") from exc
                time.sleep(min(interval * transient_streak, 15))
                continue
            if last.get("status") in {"completed", "partial", "failed", "canceled"}:
                return last
            time.sleep(interval)
        raise MinerUError(f"poll budget exhausted for job {job_id}; last={last}")


def get_mineru_client() -> MinerUClient:
    return HttpMinerUClient()
