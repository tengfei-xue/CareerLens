"""Validated confirmation contract for reviewed resume imports."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from cr_core.profile import ReplaceProfile, replace_profile
from cr_core.profile_entry import ENTRY_FORMATS


class ResumeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    @field_validator("*")
    @classmethod
    def no_null_characters(cls, value):
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("invalid control character")
        return value


class ResumeBasics(ResumeModel):
    city: str = Field(max_length=80)
    target: str = Field(max_length=160)
    summary: str = Field(max_length=1200)
    job_city: str = Field(default="", max_length=80)


class ResumeExperience(ResumeModel):
    id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=160)
    organization: str = Field(max_length=160)
    period: str = Field(max_length=80)
    description: str = Field(min_length=1, max_length=2400)
    format: str = Field(default="paragraph", max_length=16)
    summary: str = Field(default="", max_length=400)
    tags: list[str] = Field(default_factory=list, max_length=12)
    degree: str = Field(default="", max_length=32)
    link: str = Field(default="", max_length=120)

    @field_validator("id", "title", "description")
    @classmethod
    def has_content(cls, value):
        if not value.strip():
            raise ValueError("content is required")
        return value

    @field_validator("format")
    @classmethod
    def valid_format(cls, value):
        if value not in ENTRY_FORMATS:
            raise ValueError("format must be structured, bullets or paragraph")
        return value

    @field_validator("tags")
    @classmethod
    def valid_tags(cls, value):
        cleaned = [tag.strip() for tag in value]
        if any(not tag or len(tag) > 32 for tag in cleaned):
            raise ValueError("tags must contain 1 to 32 characters")
        return list(dict.fromkeys(cleaned))


class ReviewedProfile(ResumeModel):
    basics: ResumeBasics
    work: list[ResumeExperience] = Field(max_length=200)
    projects: list[ResumeExperience] = Field(max_length=200)
    learning: list[ResumeExperience] = Field(max_length=200)

    @model_validator(mode="after")
    def valid_aggregate(self):
        entries = self.work + self.projects + self.learning
        if len(entries) > 200 or len({entry.id for entry in entries}) != len(entries):
            raise ValueError("invalid entry count or duplicate identity")
        return self


class ConfirmResume(ResumeModel):
    request_id: UUID = Field(strict=False)
    expected_revision: StrictInt = Field(ge=0, le=100000)
    content: ReviewedProfile


def confirm_resume(engine, identity, request: ConfirmResume):
    # Deliberately no source_version_id: no retained source file is being asserted.
    return replace_profile(
        engine,
        identity,
        ReplaceProfile(
            request_id=request.request_id,
            expected_revision=request.expected_revision,
            content=request.content.model_dump(),
        ),
    )
