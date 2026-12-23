"""Application settings, read from environment variables and an optional .env file."""

from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All tunables in one place. Secrets are never logged or written to disk."""

    model_config = SettingsConfigDict(env_file=".env", env_prefix="SOW_", extra="ignore")

    data_dir: Path = Path("data")
    log_level: str = "INFO"

    # File validation
    max_file_mb: int = Field(default=25, ge=1, le=500)
    max_docx_uncompressed_mb: int = Field(default=200, ge=1)

    # Chunking and indexing
    chunk_size: int = Field(default=1200, ge=200)
    chunk_overlap: int = Field(default=150, ge=0)
    collection_name: str = "sow_knowledge"
    embedding_provider: Literal["local_onnx"] = "local_onnx"

    # Policy extraction with Claude
    llm_model: str = "claude-opus-5-5"
    llm_max_tokens: int = Field(default=16000, ge=1024)
    llm_timeout_seconds: float = Field(default=300.0, gt=0)
    llm_max_retries: int = Field(default=2, ge=0)
    extraction_section_chars: int = Field(default=12000, ge=1000)
    # Requirement analysis: the cross-document consolidation prompt is never silently truncated;
    # above this size the run stops with a clear error instead.
    consolidation_max_chars: int = Field(default=400_000, ge=10_000)
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    # Web API login (sow web serve). Only a PBKDF2 hash is stored: sow web hash-password
    web_username: str | None = None
    web_password_hash: SecretStr | None = None

    @cached_property
    def knowledge_dir(self) -> Path:
        return self.data_dir / "knowledge"

    @property
    def raw_dir(self) -> Path:
        return self.knowledge_dir / "raw"

    @property
    def chroma_dir(self) -> Path:
        return self.knowledge_dir / "chroma"

    @property
    def registry_path(self) -> Path:
        return self.knowledge_dir / "registry.json"

    @property
    def policy_path(self) -> Path:
        return self.knowledge_dir / "sop_policy.json"

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def audit_log_path(self) -> Path:
        return self.data_dir / "audit" / "audit.jsonl"

    @property
    def max_file_bytes(self) -> int:
        return self.max_file_mb * 1024 * 1024

    def ensure_dirs(self) -> None:
        for path in (self.raw_dir, self.chroma_dir, self.projects_dir, self.audit_log_path.parent):
            path.mkdir(parents=True, exist_ok=True)
