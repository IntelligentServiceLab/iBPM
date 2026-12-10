"""Read-only access to immutable process-model repository sources."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import ClassVar

from app.schemas import (
    ProcessCapabilities,
    ProcessModelDetailResponse,
    ProcessNotation,
    ProcessRepresentation,
    ProcessVersionListResponse,
    ProcessVersionMetadata,
)
from app.services.dot_to_bpmn import DotToBpmnConverter
from app.services.library_store import (
    ProcessLibraryError,
    _connect,
    content_hash,
    list_versions,
    read_version,
)
from model2text.dot_utils import DotPreparationError, prepare_dot_preview


class ProcessModelDetailError(RuntimeError):
    """Base error raised by the repository detail boundary."""


class InvalidProcessIdentityError(ProcessModelDetailError):
    """Raised when a client identity is not a safe repository basename."""


class ProcessModelNotFoundError(ProcessModelDetailError):
    """Raised when a requested repository source does not exist."""


class ProcessModelTooLargeError(ProcessModelDetailError):
    """Raised when reading a source would exceed the configured detail limit."""


class ProcessModelEncodingError(ProcessModelDetailError):
    """Raised when a repository source is not valid UTF-8 text."""


def classify_dot_notation(content: str) -> tuple[ProcessNotation, float]:
    """Classify known workflow structure without treating `.gv` as a notation."""

    if "START_NODE" in content and "END_NODE" in content and "->" in content:
        return "workflow_graph", 1.0
    return "unknown", 0.0


class ProcessModelDetailService:
    """Resolve basename-only model identities inside one configured dataset root."""

    allowed_suffixes: ClassVar[set[str]] = {".gv", ".dot"}

    def __init__(self, dataset_dir: str, max_bytes: int = 2_000_000,
                 database_path: str | None = None) -> None:
        self.dataset_dir = Path(dataset_dir).resolve()
        self.max_bytes = max_bytes
        self.converter = DotToBpmnConverter(max_bytes=max_bytes)
        self.database_path = database_path

    def get(self, process_id: str, version_id: str | None = None) -> ProcessModelDetailResponse:
        """Return immutable source content plus separately prepared preview DOT."""

        if re.fullmatch(r"process_[A-Za-z0-9_-]+", process_id):
            return self._stored_detail(process_id, version_id)
        from app.services.auth_context import principal
        if principal.get() is not None:
            from app.core.config import get_settings
            from app.services.baseline_catalog import catalog
            settings = get_settings()
            try:
                manifest, asset = catalog(settings)
            except (ValueError, OSError) as exc:
                raise ProcessLibraryError("Public baseline unavailable or not admitted") from exc
            if not any(i["process_id"] == process_id for i in manifest["items"]):
                raise ProcessModelNotFoundError("Public process not found")
        if version_id is not None:
            raise InvalidProcessIdentityError("Directory sources do not have stored version IDs")
        if (
            not process_id
            or Path(process_id).name != process_id
            or "/" in process_id
            or "\\" in process_id
        ):
            raise InvalidProcessIdentityError("Process identity must be a repository basename")
        suffix = Path(process_id).suffix.lower()
        if suffix not in self.allowed_suffixes:
            raise InvalidProcessIdentityError("Process source format is not allowed")
        path = (self.dataset_dir / process_id).resolve()
        try:
            path.relative_to(self.dataset_dir)
        except ValueError as exc:
            raise InvalidProcessIdentityError(
                "Process identity escaped the repository root"
            ) from exc
        if not path.is_file():
            raise ProcessModelNotFoundError(f"Process model not found: {process_id}")
        size = path.stat().st_size
        if size > self.max_bytes:
            raise ProcessModelTooLargeError(
                f"Process model exceeds the {self.max_bytes}-byte detail limit"
            )
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise ProcessModelEncodingError("Process model must be valid UTF-8 text") from exc

        notation, confidence = classify_dot_notation(content)
        preview: ProcessRepresentation | None = None
        preview_error: str | None = None
        try:
            preview = ProcessRepresentation(
                format="dot",
                content=prepare_dot_preview(content, max_bytes=self.max_bytes),
            )
        except DotPreparationError as exc:
            preview_error = str(exc)
        conversion_result = self.converter.convert(process_id, content)
        editor_representation = conversion_result.editor_representation
        if principal.get() is not None:
            source_entry = next(i for i in manifest["items"] if i["process_id"] == process_id)
            if content_hash(content) != source_entry["source_sha256"]:
                raise ProcessLibraryError("Public source integrity failure")
        return ProcessModelDetailResponse(
            process_id=process_id,
            notation=notation,
            notation_confidence=confidence,
            source_representation=ProcessRepresentation(format="dot", content=content),
            preview_representation=preview,
            preview_error=preview_error,
            editor_representation=editor_representation,
            conversion=conversion_result.conversion,
            capabilities=ProcessCapabilities(
                preview=preview is not None,
                edit=editor_representation is not None,
                export=["bpmn_xml", "dot"] if editor_representation is not None else ["dot"],
                visual_export=["svg", "png"] if editor_representation is not None else [],
                source_export=["bpmn_xml", "dot"] if editor_representation is not None else ["dot"],
            ),
            checksum_sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
            library_id="public" if principal.get() is not None else None,
            snapshot_id=asset if principal.get() is not None else None,
        )

    def _stored_detail(self, process_id: str, version_id: str | None) -> ProcessModelDetailResponse:
        row = read_version(self.database_path or "./cache/process_library.sqlite3", process_id, version_id)
        from app.services.library_pipeline import indexed_versions
        indexed = row["version_id"] in indexed_versions(self.database_path or "./cache/process_library.sqlite3")
        with _connect(self.database_path or "./cache/process_library.sqlite3") as connection:
            generated = connection.execute("SELECT content,checksum_sha256 FROM descriptions WHERE version_id=? AND source_type='model' ORDER BY created_at DESC LIMIT 1",
                (row["version_id"],)).fetchone()
            if generated:
                if content_hash(generated["content"]) != generated["checksum_sha256"]:
                    raise ProcessLibraryError("Stored model description failed integrity verification")
                row["description"], row["description_source"] = generated["content"], "model"
        content, source_format = row["content"], row["format"]
        if len(content.encode("utf-8")) > self.max_bytes:
            raise ProcessModelTooLargeError("Stored process exceeds detail size limit")
        source = ProcessRepresentation(format=source_format, content=content)
        editor = preview = None
        conversion = None
        preview_error = None
        if source_format == "bpmn_xml":
            editor = source
        elif source_format == "dot":
            try:
                preview = ProcessRepresentation(
                    format="dot", content=prepare_dot_preview(content, max_bytes=self.max_bytes)
                )
            except DotPreparationError as exc:
                preview_error = str(exc)
            result = self.converter.convert(process_id + ".gv", content)
            editor, conversion = result.editor_representation, result.conversion
        exports = [source_format]
        if editor is not None and "bpmn_xml" not in exports:
            exports.insert(0, "bpmn_xml")
        return ProcessModelDetailResponse(
            process_id=process_id, library_id=row["library_id"], version_id=row["version_id"],
            title=row["title"], description=row["description"],
            description_source=row["description_source"],
            indexed=indexed,
            notation=row["notation"], notation_confidence=1.0 if row["notation"] != "unknown" else 0.0,
            source_representation=source, preview_representation=preview,
            preview_error=preview_error, editor_representation=editor, conversion=conversion,
            checksum_sha256=row["checksum_sha256"],
            capabilities=ProcessCapabilities(
                preview=editor is not None or preview is not None, edit=editor is not None,
                export=exports, source_export=exports,
                visual_export=["svg", "png"] if editor is not None else [],
            ),
        )

    def versions(self, process_id: str) -> ProcessVersionListResponse:
        """Return metadata only; historical content is fetched explicitly."""
        if not re.fullmatch(r"process_[A-Za-z0-9_-]+", process_id):
            raise InvalidProcessIdentityError("Version history requires a stored process identity")
        rows = list_versions(self.database_path or "./cache/process_library.sqlite3", process_id)
        from app.services.library_pipeline import indexed_versions
        indexed = indexed_versions(self.database_path or "./cache/process_library.sqlite3")
        return ProcessVersionListResponse(process_id=process_id, versions=[
            ProcessVersionMetadata(
                **{key: row[key] for key in (
                    "process_id", "library_id", "version_id", "parent_version_id", "title",
                    "description", "description_source", "format", "notation", "checksum_sha256", "created_at",
                )},
                is_current=row["version_id"] == row["current_version_id"],
                indexed=row["version_id"] in indexed,
            ) for row in rows
        ])
