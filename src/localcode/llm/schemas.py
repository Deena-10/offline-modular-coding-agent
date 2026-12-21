"""Pydantic models for Planner and Reviewer JSON outputs (Phase 6)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class PlannedModuleFile(BaseModel):
    """Single file declared inside a Planner module."""

    action: Literal["create", "edit", "tests"]
    path: str = Field(min_length=1)


class PlannedModule(BaseModel):
    """Single planned module matching .agent/modules/NN_name.md structure."""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    goal: str = Field(min_length=1)
    files: list[PlannedModuleFile] = Field(min_length=2)
    allowed_imports: list[str] = Field(default_factory=list)
    interfaces: list[str] = Field(min_length=1)
    depends_on: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(min_length=1)
    examples: list[str] = Field(min_length=3, max_length=5)

    @field_validator("id", "name", "goal")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned

    @field_validator("interfaces", "acceptance_criteria", "examples")
    @classmethod
    def _non_empty_items(cls, items: list[str]) -> list[str]:
        cleaned = [item.strip() for item in items if item and item.strip()]
        if not cleaned:
            raise ValueError("List must contain at least one non-empty item.")
        return cleaned


class FeaturePlan(BaseModel):
    """Complete feature plan output by the Planner role."""

    modules: list[PlannedModule] = Field(min_length=1)


class ReviewResult(BaseModel):
    """Strict JSON output from the optional Reviewer role."""

    approved: bool
    missing_requirements: list[str] = Field(default_factory=list)
    patch_instructions: str = ""
