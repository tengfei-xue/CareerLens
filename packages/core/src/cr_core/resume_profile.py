"""Validated confirmation contract for reviewed resume imports."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from cr_core.profile import ReplaceProfile, replace_profile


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

    @field_validator("id", "title", "description")
    @classmethod
    def has_content(cls, value):
        if not value.strip():
            raise ValueError("content is required")
        return value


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
