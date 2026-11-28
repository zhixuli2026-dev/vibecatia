"""Create native, editable catalog solids at documented reference dimensions."""

from math import cos, pi, sin, sqrt
from re import IGNORECASE, compile
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, uuid5

from pydantic import Field, ValidationError, model_validator

from . import model


WASHERS = {6: (6.4, 12, 1.6), 8: (8.4, 16, 1.6), 10: (10.5, 20, 2),
           12: (13, 24, 2.5), 16: (17, 30, 3), 20: (21, 37, 3)}
SOCKET_SCREWS = {4: (7, 4, 3, 2, 0.7), 5: (8.5, 5, 4, 2.5, 0.8), 6: (10, 6, 5, 3, 1),
                 8: (13, 8, 6, 4, 1.25), 10: (16, 10, 8, 5, 1.5), 12: (18, 12, 10, 6, 1.75)}
LENGTHS = (10, 12, 16, 20, 25, 30, 35, 40, 45, 50, 60, 70, 80)
CATALOG_TERM = compile(
    r"(?<![a-z0-9])ISO\s*(4762|7089)\s*[,，:：-]?\s*M\s*([0-9]{1,2})(?![0-9])(?:\s*[x×*]\s*([0-9]{1,3})(?![0-9]))?",
    IGNORECASE,
)


class Selection(model.Record):
    family: Literal["iso7089", "iso4762"]
    size: int
    length: Annotated[int, Field(gt=0)] | None = None

    @model_validator(mode="after")
    def catalogued(self):
        if self.family == "iso7089":
            if self.size not in WASHERS or self.length is not None:
                raise ValueError("Select a listed washer size")
        elif self.size not in SOCKET_SCREWS or self.length not in LENGTHS:
            raise ValueError("Select a listed nominal screw size and length")
        return self


def catalogue():
    return [
        {"id": "iso7089", "name": "ISO 7089 平垫圈", "sizes": list(WASHERS), "lengths": []},
        {"id": "iso4762", "name": "ISO 4762 内六角圆柱头螺钉", "sizes": list(SOCKET_SCREWS), "lengths": LENGTHS},
    ]


def mentioned(text):
    selections = {}
    for number, size, length in CATALOG_TERM.findall(text):
        try:
            selection = Selection(family="iso" + number, size=int(size), length=int(length) if length else None)
        except ValidationError:
            continue
        selections[(selection.family, selection.size, selection.length)] = selection
    return list(selections.values())


def part_id(owner, selection):
    return uuid5(NAMESPACE_URL, f"vibecatia/standard-parts/1/{owner}/{selection.family}/{selection.size}/{selection.length}")


def _parameter(name):
    return {"parameter": name}


def _disc(identifier, parameter, offset=0, openings=None):
    return {"kind": "sketch", "id": identifier, "offset": offset,
            "profiles": [{"kind": "circle", "diameter": _parameter(parameter)}], "openings": openings or []}


def _pad(identifier, sketch, length):
    return {"kind": "extrude", "id": identifier, "sketch": sketch, "distance": _parameter(length)}


def _washer(size):
    bore, diameter, thickness = WASHERS[size]
    values = {"bore": bore, "diameter": diameter, "thickness": thickness}
    features = [_disc("outline", "diameter", openings=[{"kind": "circle", "diameter": _parameter("bore")}]),
                _pad("washer", "outline", "thickness")]
    return f"ISO 7089 M{size} 平垫圈", values, features, "washer"


def _socket_screw(size, length, head=None):
    diameter, height, flats, depth, pitch = head if head is not None else SOCKET_SCREWS[size]
    values = {"shank_diameter": size, "length": length, "head_diameter": diameter, "head_height": height,
              "socket_width": flats, "socket_depth": depth, "thread_pitch": pitch,
              "top_z": {"expression": "[length] + [head_height]"}}
    points = []
    for index in range(6):
        angle = index * pi / 3
        names = f"socket_x{index}", f"socket_y{index}"
        for name, coefficient in zip(names, (cos(angle) / sqrt(3), sin(angle) / sqrt(3))):
            values[name] = {"expression": f"[socket_width] * {coefficient:.15f}"}
        points.append([_parameter(name) for name in names])
    features = [
        _disc("stem_profile", "shank_diameter"), _pad("stem", "stem_profile", "length"),
        _disc("head_profile", "head_diameter", _parameter("length")), _pad("head", "head_profile", "head_height"),
        {"kind": "boolean", "id": "joined", "base": "stem", "tool": "head", "operation": "union"},
        {"kind": "sketch", "id": "socket_profile", "offset": _parameter("top_z"),
         "profiles": [{"kind": "polygon", "points": points}]},
        {"kind": "pocket", "id": "screw", "body": "joined", "sketch": "socket_profile", "depth": _parameter("socket_depth")},
    ]
    return f"ISO 4762 M{size}×{length} 内六角圆柱头螺钉", values, features, "screw"


def build(selection):
    data = (_washer(selection.size) if selection.family == "iso7089" else _socket_screw(selection.size, selection.length))
    return _build_part(data)


def enterprise_screw(entry, origin):
    screw = _socket_screw(entry.shank_mm,entry.length_mm,
                         (entry.head_mm,entry.head_height_mm,entry.socket_mm,entry.socket_depth_mm,entry.pitch_mm))
    _,document = _build_part(screw)
    return document.model_copy(update={"catalog_origin":origin})


def _build_part(data):
    name, values, features, output = data
    parameters = {key: {"value": value, "unit": "mm"} if isinstance(value, (int, float)) else value
                  for key, value in values.items()}
    publications = {
        "中心轴": {"kind": "axis", "direction": "Z"},
        "底面": {"kind": "plane", "reference": {"source": output, "side": "-Z"}},
        "顶面": {"kind": "plane", "reference": {"source": output, "side": "+Z"}},
    }
    if output == "screw":
        publications["座面中心"] = {"kind": "point", "position": [0, 0, _parameter("length")]}
    return name, model.Document.model_validate({
        "parameters": parameters, "features": features, "outputs": [output], "publications": publications,
    })
