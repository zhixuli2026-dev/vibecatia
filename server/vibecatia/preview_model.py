"""Typed candidates for recoverable, cancellable geometry previews."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, TypeAdapter

from . import assembly_model as assembly, drawing_model as drawing, model


class Preview(model.Record):
    base_revision: Annotated[int, Field(ge=0)]


class Part(Preview):
    kind: Literal["part"]
    document: model.Document


class Assembly(Preview):
    kind: Literal["assembly"]
    document_id: UUID
    document: assembly.Assembly


class Drawing(Preview):
    kind: Literal["drawing"]
    document_id: UUID
    document: drawing.Drawing


Candidate = Annotated[Part | Assembly | Drawing, Field(discriminator="kind")]
candidate_schema = TypeAdapter(Candidate)


class Request(model.Record):
    command_id: UUID
    preview: Candidate


def drawing_root(document):
    return assembly.Assembly(instances=[assembly.Instance(id="model", name=document.title, source=document.source, fixed=True)])
