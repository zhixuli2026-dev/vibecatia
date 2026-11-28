"""An explicit allowlist for derived external geometry and approved interfaces."""

from typing import Annotated
from uuid import UUID

from pydantic import Field, model_validator

from .model import Identifier, PublicationName, Record


class SupplierComponent(Record):
    path: Annotated[tuple[Identifier, ...], Field(min_length=1, max_length=8)]
    alias: Identifier
    exterior: Identifier
    publications: Annotated[dict[PublicationName, PublicationName], Field(max_length=32)] = Field(
        default_factory=dict
    )
    marks: Annotated[dict[Identifier, Identifier], Field(max_length=32)] = Field(default_factory=dict)


class SupplierRelease(Record):
    id: Identifier
    title: PublicationName
    components: Annotated[list[SupplierComponent], Field(min_length=1, max_length=31)]

    @model_validator(mode="after")
    def distinct_occurrences(self):
        if len({p.path for p in self.components}) != len(self.components) or len(
            {p.alias for p in self.components}
        ) != len(self.components):
            raise ValueError("对外交付的实例路径与公开名称必须各自唯一。")
        return self


class SupplierRequest(Record):
    release: Identifier
    assembly_id: UUID
    revision: Annotated[int, Field(ge=1)]
