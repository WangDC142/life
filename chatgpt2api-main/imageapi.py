from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Iterable

import requests


class ImageAPIError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None, payload: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


class ImageAPI:
    """Small client for chatgpt2api compatible image APIs.

    Copy this file into another Python project and install requests:

        pip install requests

    Example:

        api = ImageAPI("http://localhost:8000", "chatgpt2api")
        result = api.generate("一只赛博朋克风格的猫", response_format="url")
        print(result["data"][0]["url"])
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: int = 300,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        if self.base_url.endswith("/v1"):
            self.api_base = self.base_url
            self.root_url = self.base_url[:-3].rstrip("/")
        else:
            self.root_url = self.base_url
            self.api_base = f"{self.base_url}/v1"
        self.api_key = api_key
        self.timeout = timeout
        self.session = session or requests.Session()

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        url = path if path.startswith("http") else f"{self.root_url}{path}"
        headers = dict(self.headers)
        headers.update(kwargs.pop("headers", {}) or {})
        try:
            response = self.session.request(
                method,
                url,
                headers=headers,
                timeout=kwargs.pop("timeout", self.timeout),
                **kwargs,
            )
        except requests.RequestException as exc:
            raise ImageAPIError(f"Request failed: {exc}") from exc

        if response.status_code >= 400:
            payload = self._safe_json(response)
            message = self._error_message(payload) or response.text or f"HTTP {response.status_code}"
            raise ImageAPIError(message, response.status_code, payload)
        return self._safe_json(response)

    @staticmethod
    def _safe_json(response: requests.Response) -> Any:
        try:
            return response.json()
        except ValueError:
            return response.text

    @staticmethod
    def _error_message(payload: Any) -> str:
        if isinstance(payload, str):
            return payload
        if not isinstance(payload, dict):
            return ""
        detail = payload.get("detail")
        if isinstance(detail, dict):
            error = detail.get("error")
            if isinstance(error, dict):
                return str(error.get("message") or "")
            return str(error or "")
        if isinstance(detail, str):
            return detail
        error = payload.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or "")
        return str(error or payload.get("message") or "")

    def models(self) -> dict[str, Any]:
        """List available models."""
        return self._request("GET", "/v1/models")

    def generate(
        self,
        prompt: str,
        *,
        model: str = "gpt-image-2",
        n: int = 1,
        size: str | None = None,
        response_format: str = "url",
        stream: bool = False,
    ) -> dict[str, Any]:
        """Generate images using POST /v1/images/generations."""
        body: dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "n": n,
            "response_format": response_format,
        }
        if size:
            body["size"] = size
        if stream:
            body["stream"] = True
        return self._request("POST", "/v1/images/generations", json=body)

    def edit(
        self,
        images: str | Path | Iterable[str | Path],
        prompt: str,
        *,
        model: str = "gpt-image-2",
        n: int = 1,
        size: str | None = None,
        response_format: str = "url",
    ) -> dict[str, Any]:
        """Edit one or more local images using POST /v1/images/edits."""
        image_paths = [images] if isinstance(images, (str, Path)) else list(images)
        opened = []
        files = []
        try:
            for image_path in image_paths:
                path = Path(image_path)
                handle = path.open("rb")
                opened.append(handle)
                files.append(("image", (path.name, handle, self._mime_type(path))))

            data: dict[str, Any] = {
                "model": model,
                "prompt": prompt,
                "n": str(n),
                "response_format": response_format,
            }
            if size:
                data["size"] = size
            return self._request("POST", "/v1/images/edits", data=data, files=files)
        finally:
            for handle in opened:
                handle.close()

    def edit_by_url(
        self,
        image_urls: str | Iterable[str],
        prompt: str,
        *,
        model: str = "gpt-image-2",
        n: int = 1,
        size: str | None = None,
        response_format: str = "url",
    ) -> dict[str, Any]:
        """Edit image URLs using the JSON variant accepted by this project."""
        urls = [image_urls] if isinstance(image_urls, str) else list(image_urls)
        body: dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "n": n,
            "response_format": response_format,
            "images": [{"image_url": url} for url in urls],
        }
        if size:
            body["size"] = size
        return self._request("POST", "/v1/images/edits", json=body)

    def chat(
        self,
        prompt: str,
        *,
        model: str = "auto",
        stream: bool = False,
    ) -> dict[str, Any]:
        """Call POST /v1/chat/completions for simple text chat."""
        return self._request(
            "POST",
            "/v1/chat/completions",
            json={
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "stream": stream,
            },
        )

    def create_generation_task(
        self,
        client_task_id: str,
        prompt: str,
        *,
        model: str = "gpt-image-2",
        size: str | None = None,
    ) -> dict[str, Any]:
        """Submit an async image generation task."""
        body: dict[str, Any] = {
            "client_task_id": client_task_id,
            "model": model,
            "prompt": prompt,
        }
        if size:
            body["size"] = size
        return self._request("POST", "/api/image-tasks/generations", json=body)

    def create_edit_task(
        self,
        client_task_id: str,
        images: str | Path | Iterable[str | Path],
        prompt: str,
        *,
        model: str = "gpt-image-2",
        size: str | None = None,
    ) -> dict[str, Any]:
        """Submit an async image edit task."""
        image_paths = [images] if isinstance(images, (str, Path)) else list(images)
        opened = []
        files = []
        try:
            for image_path in image_paths:
                path = Path(image_path)
                handle = path.open("rb")
                opened.append(handle)
                files.append(("image", (path.name, handle, self._mime_type(path))))

            data: dict[str, Any] = {
                "client_task_id": client_task_id,
                "model": model,
                "prompt": prompt,
            }
            if size:
                data["size"] = size
            return self._request("POST", "/api/image-tasks/edits", data=data, files=files)
        finally:
            for handle in opened:
                handle.close()

    def get_tasks(self, ids: Iterable[str] | None = None) -> dict[str, Any]:
        task_ids = [str(item) for item in ids or [] if str(item)]
        query = f"?ids={','.join(task_ids)}" if task_ids else ""
        return self._request("GET", f"/api/image-tasks{query}")

    def wait_task(
        self,
        task_id: str,
        *,
        interval: float = 2.0,
        timeout: float = 300.0,
    ) -> dict[str, Any]:
        """Poll one async task until success/error."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            result = self.get_tasks([task_id])
            items = result.get("items") if isinstance(result, dict) else []
            task = items[0] if items else None
            if isinstance(task, dict) and task.get("status") in {"success", "error"}:
                return task
            time.sleep(interval)
        raise ImageAPIError(f"Task timed out: {task_id}")

    def download(self, url: str, output_path: str | Path) -> Path:
        """Download a generated image URL to a local file."""
        path = Path(output_path)
        response = self.session.get(url, timeout=self.timeout)
        if response.status_code >= 400:
            raise ImageAPIError(f"Download failed: HTTP {response.status_code}", response.status_code)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(response.content)
        return path

    @staticmethod
    def _mime_type(path: Path) -> str:
        suffix = path.suffix.lower()
        if suffix in {".jpg", ".jpeg"}:
            return "image/jpeg"
        if suffix == ".webp":
            return "image/webp"
        return "image/png"


if __name__ == "__main__":
    api = ImageAPI("http://localhost:8000", "chatgpt2api")
    result = api.generate("一张极简风格的产品海报", response_format="url")
    print(result)
