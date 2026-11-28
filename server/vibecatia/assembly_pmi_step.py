"""Export occurrence-level AP242 marks on the B-rep and assembly graph written by OCCT."""

from uuid import uuid4

from OCP.STEPConstruct import STEPConstruct
from OCP.StepRepr import StepRepr_NextAssemblyUsageOccurrence, StepRepr_ProductDefinitionShape
from OCP.StepShape import StepShape_AdvancedFace, StepShape_ShapeDefinitionRepresentation
from OCP.TCollection import TCollection_HAsciiString

from .assembly_model import PartSource
from .assembly_pmi_views import write_views


def _ref(identifier):
    return f"#{identifier}"


class AssemblyAnnotations:
    """OCCT 8 has no bindings for CPSA and MLRD. Write those relationships in Part 21."""

    def __init__(self, root, definitions, marks):
        self.root = root
        self.definitions = definitions
        self.marks = marks
        self.names = {}
        self.copies = {}
        self.bounds = {}
        self.records = []

    def occurrence_name(self, context, identifier, name):
        key = "VibeCATIA_OCC_" + uuid4().hex
        self.names[key] = (context, identifier, name)
        return key

    def prepare(self, writer):
        control = writer.Writer()
        model = control.Model()
        self.next = model.NbEntities()
        found = {}
        represented = {}
        labels = {}
        for index in range(1, model.NbEntities() + 1):
            entity = model.Value(index)
            number = model.IdentLabel(entity) or index
            self.next = max(self.next, number)
            labels[entity] = _ref(number)
            if isinstance(entity, StepRepr_NextAssemblyUsageOccurrence):
                value = entity.Name().ToCString()
                if value in self.names:
                    context, identifier, title = self.names[value]
                    found[context, identifier] = entity
                    entity.SetName(TCollection_HAsciiString(title))
            if isinstance(entity, StepShape_ShapeDefinitionRepresentation):
                definition = entity.Definition().PropertyDefinition()
                if isinstance(definition, StepRepr_ProductDefinitionShape):
                    product = definition.Definition().ProductDefinition()
                    if product is not None:
                        represented[product] = (definition, entity.UsedRepresentation())
        if len(found) != len(self.names):
            raise ValueError("STEP 装配中无法唯一定位总装标注所需的实例。")

        def label(entity):
            if entity not in labels:
                raise ValueError("STEP 总装标注的目标未被写入数据段。")
            return labels[entity]

        def representation(product):
            if product not in represented:
                raise ValueError("STEP 中缺少总装标注所需的产品定义。")
            definition, geometry = represented[product]
            return label(definition), label(geometry)

        finder = control.WS().TransferWriter().FinderProcess()
        unit = self._add("LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.)", complex_entity=True)
        zone_form = self._add("TOLERANCE_ZONE_FORM('cylindrical or circular')")
        planar_form = self._add("TOLERANCE_ZONE_FORM('between two equidistant complex surfaces or two parallel planes')")
        path_labels = {}
        aspects = {}
        occurrence_aspects = {}

        def location(root, target, name):
            context = root
            document = self.root if root is None else self.definitions[root][1]
            chain = []
            for identifier in target.path:
                occurrence = found[context, identifier]
                chain.append(occurrence)
                context = next(item.source for item in document.instances if item.id == identifier)
                if not isinstance(context, PartSource):
                    document = self.definitions[context][1]
            root_definition, _ = representation(chain[0].RelatingProductDefinition())
            leaf, geometry = representation(chain[-1].RelatedProductDefinition())
            copy = self.copies[target.part].ModifiedShape(target.entity.wrapped)
            face = STEPConstruct.FindEntity_s(finder, copy)
            if not isinstance(face, StepShape_AdvancedFace):
                raise ValueError(f"总装标注 {name} 的 B-rep 面无法在 STEP 中定位。")
            feature = label(face)
            if feature not in aspects:
                aspect = self._add(f"SHAPE_ASPECT('',$,{leaf},.T.)")
                self._add(f"GEOMETRIC_ITEM_SPECIFIC_USAGE('',$,{aspect},{geometry},{feature})")
                aspects[feature] = aspect
            path = tuple(map(label, chain))
            if path not in path_labels:
                path_labels[path] = path[0] if len(path) == 1 else self._add(
                    f"MULTI_LEVEL_REFERENCE_DESIGNATOR('path-{self.next + 1}','',$,*,*,$,({','.join(path)}))")
            key = path, feature
            if key not in occurrence_aspects:
                occurrence_aspects[key] = self._add(
                    f"COMPONENT_PATH_SHAPE_ASPECT('',$,{root_definition},.T.,{path_labels[path]},{aspects[feature]})")
            return root_definition, occurrence_aspects[key], chain[0].RelatingProductDefinition()

        for root, marks in self.marks.items():
            local = {}
            root_definition = None
            root_product = None
            for mark in marks:
                identifier = mark.details["id"]
                root_definition, aspect, root_product = location(root, mark, identifier)
                members = [aspect, *(location(root, item, identifier)[1] for item in mark.other_targets)]
                if mark.details["kind"] == "position" and len(members) > 1:
                    pattern = self._add(f"COMPOSITE_GROUP_SHAPE_ASPECT('','pattern of features',{root_definition},.T.)")
                    for member in members:
                        self._add(f"SHAPE_ASPECT_RELATIONSHIP('',$,{pattern},{member})")
                    members = [pattern]
                local[identifier] = members
            semantics = self._add_tolerances(marks, local, root_definition, unit, zone_form, planar_form)
            document = self.root if root is None else self.definitions[root][1]
            if document.annotation_views:
                geometry = represented[root_product][1]
                write_views(self._add, document.annotation_views, marks, semantics, self.bounds[root],
                            label(geometry), label(geometry.ContextOfItems()))

    def _add(self, item, *, complex_entity=False):
        self.next += 1
        content = f"({item})" if complex_entity else item
        self.records.append(f"#{self.next} = {content};")
        return _ref(self.next)

    def _add_tolerances(self, marks, aspects, definition, unit, cylindrical_form, planar_form):
        datums = {}
        semantic = {}
        for mark in marks:
            entry = mark.details
            if entry["kind"] != "datum":
                continue
            feature = self._add(f"DATUM_FEATURE('',$,{definition},.T.)")
            semantic[entry["id"]] = [feature]
            datums[entry["id"]] = datum = self._add(f"DATUM('',$,{definition},.F.,'{entry['letter']}')")
            self._add(f"SHAPE_ASPECT_RELATIONSHIP('',$,{feature},{datum})")
            for reference in aspects[entry["id"]]:
                self._add(f"SHAPE_ASPECT_RELATIONSHIP('',$,{feature},{reference})")
        for mark in marks:
            entry = mark.details
            kind = entry["kind"]
            if kind == "datum":
                continue
            zone_form = cylindrical_form if kind == "position" else planar_form
            previous = None
            semantic[entry["id"]] = frames = []
            for index, row in enumerate([entry, *entry.get("refinements", [])], 1):
                identifier = entry["id"] if index == 1 else f"{entry['id']} frame {index}"
                frame = self._frame(kind, identifier, row, aspects[entry["id"]][0], definition, datums, unit, zone_form)
                if previous:
                    self._add(f"GEOMETRIC_TOLERANCE_RELATIONSHIP('composite','',{previous},{frame})")
                frames.append(frame)
                previous = frame
        return semantic

    def _frame(self, kind, identifier, entry, aspect, definition, datums, unit, zone_form):
        materials = {"MMC": ".MAXIMUM_MATERIAL_REQUIREMENT.", "LMC": ".LEAST_MATERIAL_REQUIREMENT.",
                     "MMB": ".MAXIMUM_MATERIAL_REQUIREMENT.", "LMB": ".LEAST_MATERIAL_REQUIREMENT."}
        datum_terms = ""
        if entry.get("datums"):
            order = []
            for item in entry["datums"]:
                boundary = materials.get(item.get("boundary"))
                modifier = f"(SIMPLE_DATUM_REFERENCE_MODIFIER({boundary}))" if boundary else "$"
                order.append(self._add(f"DATUM_REFERENCE_COMPARTMENT('',$,{definition},.F.,{datums[item['id']]},{modifier})"))
            system = self._add(f"DATUM_SYSTEM('',$,{definition},.F.,({','.join(order)}))")
            datum_terms = f"GEOMETRIC_TOLERANCE_WITH_DATUM_REFERENCE(({system})) "
        value = f"{entry['value_mm']:.14G}"
        if "." not in value:
            integer, exponent, power = value.partition("E")
            value = integer + "." + exponent + power
        magnitude = self._add(f"LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE({value}),{unit})")
        material = materials.get(entry.get("material"))
        modifier = f"GEOMETRIC_TOLERANCE_WITH_MODIFIERS(({material})) " if material else ""
        arguments = f"'{identifier}',$,{magnitude},{aspect}"
        tolerance_type = kind.upper() + "_TOLERANCE"
        if datum_terms or modifier:
            frame = self._add(f"GEOMETRIC_TOLERANCE({arguments}) {datum_terms}{modifier}{tolerance_type}()", complex_entity=True)
        else:
            frame = self._add(f"{tolerance_type}({arguments})")
        self._add(f"TOLERANCE_ZONE('',$,{definition},.F.,({frame}),{zone_form})")
        return frame

    def write(self, path):
        with path.open("r+b") as stream:
            stream.seek(-128, 2)
            tail = stream.read()
            boundary = tail.rfind(b"\nENDSEC;")
            if boundary < 0 or b"END-ISO-10303-21;" not in tail[boundary:]:
                raise ValueError("无法定位 STEP 装配数据段的结束位置。")
            stream.seek(boundary - len(tail), 2)
            stream.write(("\n" + "\n".join(self.records)).encode("ascii"))
            stream.write(tail[boundary:])
            stream.truncate()
