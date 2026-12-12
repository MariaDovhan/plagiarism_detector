"""DSpace 7/8 REST API client for ELAKPI (https://ela.kpi.ua/server/api)."""

from __future__ import annotations

import logging
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from server.document_processing.extractor import FileExtractionError, extract_text_from_bytes

logger = logging.getLogger(__name__)

_SUPPORTED_BITSTREAM_EXTS = (".pdf", ".docx", ".txt")


class DSpaceUnavailableError(RuntimeError):
    """Raised when ELAKPI DSpace API fails after retries."""


class DSpaceNotFoundError(FileNotFoundError):
    """Raised when an item or bitstream returns HTTP 404/410."""


@dataclass(slots=True)
class RemoteItemMetadata:
    """Normalized metadata extracted from a DSpace item JSON payload."""

    elakpi_id: str
    title: str
    authors: list[str]
    published_date: str | None
    source_url: str
    remote_last_modified: str | None
    bundles_href: str | None
    dc_types: tuple[str, ...] = ()
    dc_langs: tuple[str, ...] = ()


@dataclass(slots=True)
class RemoteBitstream:
    """Downloadable bitstream in a TEXT or ORIGINAL bundle."""

    uuid: str
    name: str
    mime_type: str
    size_bytes: int
    content_url: str


class DSpaceRestClient:
    """Thread-safe polite DSpace 7/8 REST API client with TEXT-bundle fast path."""

    def __init__(
        self,
        base_url: str = "https://ela.kpi.ua/server/api",
        request_delay_sec: float = 0.15,
        max_retries: int = 3,
        timeout_sec: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.request_delay_sec = request_delay_sec
        self.max_retries = max_retries
        self._client = httpx.Client(
            timeout=timeout_sec,
            follow_redirects=True,
            limits=httpx.Limits(max_connections=12, max_keepalive_connections=8),
            headers={
                "User-Agent": "KPI-Academic-Plagiarism-Detector/0.2 (+https://ela.kpi.ua)",
                "Accept": "application/json",
            },
        )
        self._throttle_lock = threading.Lock()
        self._last_request_ts = 0.0

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> DSpaceRestClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _throttle(self) -> None:
        if self.request_delay_sec <= 0:
            return
        with self._throttle_lock:
            now = time.monotonic()
            elapsed = now - self._last_request_ts
            if elapsed < self.request_delay_sec:
                sleep_for = self.request_delay_sec - elapsed
                self._last_request_ts = now + sleep_for
            else:
                sleep_for = 0.0
                self._last_request_ts = now
        if sleep_for > 0:
            time.sleep(sleep_for)

    def _request_json(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._throttle()
            try:
                resp = self._client.get(url, params=params)
                if resp.status_code in {404, 410}:
                    raise DSpaceNotFoundError(f"Resource not found: {url} ({resp.status_code})")
                if resp.status_code in {400, 401, 403, 422}:
                    resp.raise_for_status()
                if resp.status_code == 429 or resp.status_code >= 500:
                    retry_after = float(resp.headers.get("Retry-After", 1.5 * (attempt + 1)))
                    logger.warning(
                        "DSpace transient HTTP %s for %s; retrying in %.1fs",
                        resp.status_code,
                        url,
                        retry_after,
                    )
                    time.sleep(min(retry_after, 15.0))
                    continue
                resp.raise_for_status()
                return resp.json()
            except DSpaceNotFoundError:
                raise
            except (httpx.HTTPError, ValueError) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    backoff = 1.0 * (2**attempt)
                    logger.warning(
                        "DSpace request error (%s): %s; retry in %.1fs", url, exc, backoff
                    )
                    time.sleep(backoff)
                    continue
                break
        raise DSpaceUnavailableError(f"ELAKPI API request failed ({url}): {last_exc}")

    @staticmethod
    def _parse_item(item: dict[str, Any]) -> RemoteItemMetadata | None:
        uuid = item.get("uuid") or item.get("id")
        if not uuid:
            return None

        meta = item.get("metadata") or {}

        def _meta_values(field: str) -> list[str]:
            entries = meta.get(field) or []
            return [str(e["value"]).strip() for e in entries if e.get("value")]

        titles = _meta_values("dc.title")
        title = titles[0] if titles else str(item.get("name") or f"ELAKPI Item {uuid}")
        authors = _meta_values("dc.contributor.author")
        dates = _meta_values("dc.date.issued") or _meta_values("dc.date.available")
        published_date = dates[0] if dates else None

        uris = _meta_values("dc.identifier.uri")
        handle = item.get("handle")
        if uris:
            source_url = uris[0]
        elif handle:
            source_url = f"https://ela.kpi.ua/handle/{handle}"
        else:
            source_url = f"https://ela.kpi.ua/items/{uuid}"

        links = item.get("_links") or {}
        bundles_href = (links.get("bundles") or {}).get("href")
        dc_types = tuple(_meta_values("dc.type"))
        dc_langs = tuple(_meta_values("dc.language.iso"))

        return RemoteItemMetadata(
            elakpi_id=str(uuid),
            title=title,
            authors=authors,
            published_date=published_date,
            source_url=source_url,
            remote_last_modified=item.get("lastModified"),
            bundles_href=bundles_href,
            dc_types=dc_types,
            dc_langs=dc_langs,
        )

    def fetch_items_page_with_totals(
        self,
        page: int = 0,
        size: int = 50,
        query: str | None = None,
    ) -> tuple[list[RemoteItemMetadata], int, int]:
        """
        Fetch a page of items from `/discover/search/objects` (with `/core/items` fallback).
        Returns (items, total_pages, total_elements).
        """
        discover_url = f"{self.base_url}/discover/search/objects"
        params: dict[str, Any] = {
            "dsoType": "ITEM",
            "page": page,
            "size": size,
        }
        if query:
            params["query"] = query

        try:
            data = self._request_json(discover_url, params=params)
            search_res = (data.get("_embedded") or {}).get("searchResult") or {}
            page_info = search_res.get("page") or {}
            total_pages = int(page_info.get("totalPages", 0))
            total_elements = int(page_info.get("totalElements", 0))
            objects = (search_res.get("_embedded") or {}).get("objects") or []

            items: list[RemoteItemMetadata] = []
            for obj in objects:
                indexable = (obj.get("_embedded") or {}).get("indexableObject") or obj
                parsed = self._parse_item(indexable)
                if parsed is not None:
                    items.append(parsed)
            return items, total_pages, total_elements
        except DSpaceUnavailableError:
            if query:
                raise
            core_url = f"{self.base_url}/core/items"
            data = self._request_json(core_url, params={"page": page, "size": size})
            page_info = data.get("page") or {}
            total_pages = int(page_info.get("totalPages", 0))
            total_elements = int(page_info.get("totalElements", 0))
            raw_items = (data.get("_embedded") or {}).get("items") or []
            items = [p for raw in raw_items if (p := self._parse_item(raw)) is not None]
            return items, total_pages, total_elements

    def fetch_items_page(
        self,
        page: int = 0,
        size: int = 20,
        query: str | None = None,
    ) -> tuple[list[RemoteItemMetadata], int]:
        """Backward-compatible wrapper returning (items, total_pages)."""
        items, total_pages, _ = self.fetch_items_page_with_totals(
            page=page, size=size, query=query
        )
        return items, total_pages

    def check_item_exists(self, elakpi_id: str) -> bool:
        """Check whether an item UUID is still accessible in ELAKPI."""
        url = f"{self.base_url}/core/items/{elakpi_id}"
        try:
            self._request_json(url)
            return True
        except DSpaceNotFoundError:
            return False

    def fetch_item_by_identifier(self, identifier: str) -> RemoteItemMetadata:
        """
        Resolve and fetch a single ELAKPI item by full URL, handle (e.g. '123456789/40611'),
        or item UUID.
        """
        cleaned = identifier.strip().rstrip("/")
        if "/items/" in cleaned:
            item_uuid = cleaned.split("/items/")[-1].split("?")[0].strip("/")
            raw = self._request_json(f"{self.base_url}/core/items/{item_uuid}")
            parsed = self._parse_item(raw)
            if parsed is None:
                raise DSpaceNotFoundError(f"Could not parse item UUID: {item_uuid}")
            return parsed

        handle: str | None = None
        if "/handle/" in cleaned:
            parts = cleaned.split("/handle/")[-1].split("?")[0].strip("/").split("/")
            if len(parts) >= 2:
                handle = f"{parts[0]}/{parts[1]}"
        elif "/" in cleaned and not cleaned.startswith("http"):
            handle = cleaned

        if handle is not None:
            try:
                raw = self._request_json(f"{self.base_url}/pid/find", params={"id": handle})
                parsed = self._parse_item(raw)
                if parsed is not None:
                    return parsed
            except (DSpaceNotFoundError, DSpaceUnavailableError):
                pass

            items, _ = self.fetch_items_page(page=0, size=5, query=f'"{handle}"')
            for candidate in items:
                if handle in candidate.source_url:
                    return candidate
            if items:
                return items[0]
            raise DSpaceNotFoundError(f"Handle not found in ELAKPI: {handle}")

        # Otherwise treat as raw UUID
        raw = self._request_json(f"{self.base_url}/core/items/{cleaned}")
        parsed = self._parse_item(raw)
        if parsed is None:
            raise DSpaceNotFoundError(f"Item not found: {cleaned}")
        return parsed

    def _list_bundle_bitstreams(
        self,
        bundle: dict[str, Any],
        allowed_exts: tuple[str, ...],
    ) -> list[RemoteBitstream]:
        bitstreams_href = ((bundle.get("_links") or {}).get("bitstreams") or {}).get("href")
        if not bitstreams_href:
            bundle_uuid = bundle.get("uuid")
            if not bundle_uuid:
                return []
            bitstreams_href = f"{self.base_url}/core/bundles/{bundle_uuid}/bitstreams"

        bs_data = self._request_json(bitstreams_href)
        bitstreams = (bs_data.get("_embedded") or {}).get("bitstreams") or []
        results: list[RemoteBitstream] = []
        for bs in bitstreams:
            bs_uuid = bs.get("uuid")
            name = str(bs.get("name") or "")
            lower_name = name.lower()
            if not bs_uuid or not any(lower_name.endswith(ext) for ext in allowed_exts):
                continue
            content_href = ((bs.get("_links") or {}).get("content") or {}).get("href")
            if not content_href:
                content_href = f"{self.base_url}/core/bitstreams/{bs_uuid}/content"
            bs_format = ((bs.get("_embedded") or {}).get("format") or {}).get("mimetype", "")
            results.append(
                RemoteBitstream(
                    uuid=str(bs_uuid),
                    name=name,
                    mime_type=str(bs_format),
                    size_bytes=int(bs.get("sizeBytes") or 0),
                    content_url=str(content_href),
                )
            )
        return results

    def find_primary_bitstream(self, item: RemoteItemMetadata) -> RemoteBitstream | None:
        """Find the first downloadable .pdf/.docx/.txt bitstream in the ORIGINAL bundle."""
        bundles_url = item.bundles_href or f"{self.base_url}/core/items/{item.elakpi_id}/bundles"
        data = self._request_json(bundles_url)
        bundles = (data.get("_embedded") or {}).get("bundles") or []

        original_bundles = [b for b in bundles if (b.get("name") or "").upper() == "ORIGINAL"]
        if not original_bundles:
            return None

        candidates: list[RemoteBitstream] = []
        for bundle in original_bundles:
            candidates.extend(self._list_bundle_bitstreams(bundle, _SUPPORTED_BITSTREAM_EXTS))

        if not candidates:
            return None

        for ext in _SUPPORTED_BITSTREAM_EXTS:
            for cand in candidates:
                if cand.name.lower().endswith(ext):
                    return cand
        return candidates[0]

    def download_bitstream_bytes(self, bitstream: RemoteBitstream, max_bytes: int) -> bytes:
        """Download a bitstream into memory up to `max_bytes` (used for small TEXT bitstreams)."""
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._throttle()
            try:
                with self._client.stream("GET", bitstream.content_url) as resp:
                    if resp.status_code in {404, 410}:
                        raise DSpaceNotFoundError(
                            f"Bitstream not found: {bitstream.content_url} ({resp.status_code})"
                        )
                    if resp.status_code in {401, 403}:
                        raise DSpaceNotFoundError(
                            f"Bitstream embargoed/restricted ({resp.status_code})"
                        )
                    if resp.status_code == 429 or resp.status_code >= 500:
                        time.sleep(1.5 * (attempt + 1))
                        continue
                    resp.raise_for_status()
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in resp.iter_bytes(chunk_size=65536):
                        total += len(chunk)
                        if total > max_bytes:
                            raise ValueError(f"Bitstream exceeds max_bytes ({max_bytes})")
                        chunks.append(chunk)
                    return b"".join(chunks)
            except DSpaceNotFoundError:
                raise
            except (httpx.HTTPError, ValueError) as exc:
                last_exc = exc
                if isinstance(exc, ValueError):
                    raise
                if attempt < self.max_retries:
                    time.sleep(1.0 * (2**attempt))
                    continue
                break
        raise DSpaceUnavailableError(f"Failed downloading bitstream {bitstream.uuid}: {last_exc}")

    def fetch_item_fulltext(
        self,
        item: RemoteItemMetadata,
        max_size_bytes: int,
    ) -> tuple[str | None, str, str | None]:
        """
        Fetch full text for an ELAKPI item using the DSpace `TEXT` bundle fast path first,
        falling back to `ORIGINAL` bundle (.pdf/.docx/.txt via temporary directory).

        Returns (raw_text_or_none, status_code, error_message) where status_code is
        'ok', 'no_fulltext', or 'unavailable'.
        """
        bundles_url = item.bundles_href or f"{self.base_url}/core/items/{item.elakpi_id}/bundles"
        try:
            data = self._request_json(bundles_url)
        except DSpaceNotFoundError:
            return None, "unavailable", "Документ або бандли недоступні в ELAKPI (404/410)."

        bundles = (data.get("_embedded") or {}).get("bundles") or []

        # 1. Fast path: DSpace pre-extracted UTF-8 TEXT bundle (~20-60 KB vs multi-MB PDFs)
        text_bundles = [b for b in bundles if (b.get("name") or "").upper() == "TEXT"]
        for t_bundle in text_bundles:
            try:
                txt_streams = self._list_bundle_bitstreams(t_bundle, (".txt",))
            except DSpaceNotFoundError:
                continue
            for tbs in txt_streams:
                if tbs.size_bytes <= 0 or tbs.size_bytes > max_size_bytes:
                    continue
                try:
                    raw_txt_bytes = self.download_bitstream_bytes(tbs, max_bytes=max_size_bytes)
                    decoded = raw_txt_bytes.decode("utf-8", errors="replace").strip()
                    if len(decoded) >= 100:
                        return decoded, "ok", None
                except (DSpaceNotFoundError, ValueError):
                    continue

        # 2. Fallback: ORIGINAL bundle downloaded to temporary file and deleted in finally
        original_bundles = [b for b in bundles if (b.get("name") or "").upper() == "ORIGINAL"]
        if not original_bundles:
            return None, "no_fulltext", None

        candidates: list[RemoteBitstream] = []
        for o_bundle in original_bundles:
            try:
                candidates.extend(
                    self._list_bundle_bitstreams(o_bundle, _SUPPORTED_BITSTREAM_EXTS)
                )
            except DSpaceNotFoundError:
                continue

        if not candidates:
            return None, "no_fulltext", None

        chosen: RemoteBitstream | None = None
        for ext in (".txt", ".docx", ".pdf"):
            for cand in candidates:
                if cand.name.lower().endswith(ext):
                    chosen = cand
                    break
            if chosen is not None:
                break
        if chosen is None:
            chosen = candidates[0]

        if chosen.size_bytes > max_size_bytes:
            return (
                None,
                "no_fulltext",
                f"Файл перевищує ліміт розміру ({chosen.size_bytes} байт).",
            )

        with tempfile.TemporaryDirectory(prefix="elakpi_dl_") as tmp_dir:
            safe_name = Path(chosen.name).name or f"{item.elakpi_id}.pdf"
            tmp_path = Path(tmp_dir) / safe_name
            try:
                self.download_bitstream_to_path(chosen, tmp_path)
                raw_bytes = tmp_path.read_bytes()
            except DSpaceNotFoundError:
                return None, "no_fulltext", "Файл бітстріму закритий або недоступний (401/403/404)."
            finally:
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)

        try:
            extracted = extract_text_from_bytes(
                raw_bytes,
                filename=safe_name,
                max_size_bytes=max_size_bytes,
            )
        except FileExtractionError as exc:
            return None, "no_fulltext", str(exc)

        if len(extracted.strip()) < 100:
            return None, "no_fulltext", "Витягнутий текст занадто короткий для індексації."

        return extracted, "ok", None

    def download_bitstream_to_path(self, bitstream: RemoteBitstream, dest_path: Path) -> None:
        """Stream a bitstream to a temporary local file with retries."""
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._throttle()
            try:
                with self._client.stream("GET", bitstream.content_url) as resp:
                    if resp.status_code in {401, 403, 404, 410}:
                        raise DSpaceNotFoundError(
                            f"Bitstream inaccessible ({resp.status_code}): {bitstream.content_url}"
                        )
                    if resp.status_code == 429 or resp.status_code >= 500:
                        time.sleep(1.5 * (attempt + 1))
                        continue
                    resp.raise_for_status()
                    with dest_path.open("wb") as handle:
                        for chunk in resp.iter_bytes(chunk_size=65536):
                            handle.write(chunk)
                return
            except DSpaceNotFoundError:
                raise
            except (httpx.HTTPError, OSError) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    time.sleep(1.0 * (2**attempt))
                    continue
                break
        raise DSpaceUnavailableError(f"Failed downloading bitstream {bitstream.uuid}: {last_exc}")
