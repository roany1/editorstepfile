"""Document model: part definitions, assembly tree and engineering data.

Design
------
* A :class:`PartDefinition` holds one exact B-Rep shape in its own local
  coordinates (the equivalent of an XCAF "prototype"/part label).
* An :class:`AssemblyNode` is either a sub-assembly (``definition_id`` is
  ``None``) or an *instance* that references a definition. Several instances
  may share a definition: editing the definition edits all of them, while
  :meth:`Document.make_instance_unique` lets the user edit just one.
* Every node and definition has a persistent UUID that survives save/load
  and is exported as metadata to simulator interoperability packages.
* Thermal data (power, contacts, boundary conditions) is keyed by node id and
  stored in :attr:`Document.thermal`.

The model is pure Python + ``TopoDS_Shape`` references, so a snapshot for the
undo stack is cheap: shapes produced by OCCT modelling algorithms are new
objects, never mutated in place.
"""

from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass, field, replace
from typing import Callable, Iterator

from OCP.TopoDS import TopoDS_Shape

from tcad.utils import occ


def new_id() -> str:
    return uuid.uuid4().hex


@dataclass
class PartDefinition:
    id: str
    name: str
    shape: TopoDS_Shape
    part_number: str = ""
    color: tuple[float, float, float] | None = None
    material_id: str | None = None
    metadata: dict = field(default_factory=dict)

    def clone(self, new_identity: bool = False) -> "PartDefinition":
        d = replace(self, metadata=copy.deepcopy(self.metadata))
        if new_identity:
            d.id = new_id()
        return d


@dataclass
class AssemblyNode:
    id: str
    name: str
    definition_id: str | None = None
    transform: list[float] = field(default_factory=lambda: list(occ.IDENTITY))
    children: list["AssemblyNode"] = field(default_factory=list)
    visible: bool = True
    protected: bool = False
    color: tuple[float, float, float] | None = None
    metadata: dict = field(default_factory=dict)

    @property
    def is_assembly(self) -> bool:
        return self.definition_id is None

    def walk(self) -> Iterator["AssemblyNode"]:
        yield self
        for c in self.children:
            yield from c.walk()

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "definition_id": self.definition_id,
            "transform": list(self.transform),
            "visible": self.visible,
            "protected": self.protected,
            "color": list(self.color) if self.color else None,
            "metadata": self.metadata,
            "children": [c.to_dict() for c in self.children],
        }

    @staticmethod
    def from_dict(d: dict) -> "AssemblyNode":
        return AssemblyNode(
            id=d["id"],
            name=d.get("name", ""),
            definition_id=d.get("definition_id"),
            transform=list(d.get("transform") or occ.IDENTITY),
            visible=bool(d.get("visible", True)),
            protected=bool(d.get("protected", False)),
            color=tuple(d["color"]) if d.get("color") else None,
            metadata=dict(d.get("metadata") or {}),
            children=[AssemblyNode.from_dict(c) for c in d.get("children", [])],
        )


@dataclass
class InstanceView:
    """A resolved leaf instance: node + world transform + definition."""

    node: AssemblyNode
    definition: PartDefinition
    world_transform: list[float]
    path: list[str]

    @property
    def world_shape(self) -> TopoDS_Shape:
        return occ.located(self.definition.shape, self.world_transform)


class DocumentError(RuntimeError):
    pass


class Document:
    """In-memory project document."""

    def __init__(self, name: str = "Untitled") -> None:
        self.name = name
        self.units = "mm"
        self.definitions: dict[str, PartDefinition] = {}
        self.root = AssemblyNode(id=new_id(), name=name)
        self.thermal: dict = {"power": {}, "contacts": [], "boundary_conditions": [], "scenarios": ["default"]}
        self.source_files: list[dict] = []
        self.metadata: dict = {}
        self._listeners: list[Callable[[str], None]] = []

    # --- change notification ------------------------------------------
    def subscribe(self, fn: Callable[[str], None]) -> None:
        self._listeners.append(fn)

    def notify(self, what: str = "changed") -> None:
        for fn in list(self._listeners):
            fn(what)

    # --- lookup ---------------------------------------------------------
    def node(self, node_id: str) -> AssemblyNode:
        for n in self.root.walk():
            if n.id == node_id:
                return n
        raise DocumentError(f"Node {node_id} not found")

    def find_node(self, node_id: str) -> AssemblyNode | None:
        try:
            return self.node(node_id)
        except DocumentError:
            return None

    def parent_of(self, node_id: str) -> AssemblyNode | None:
        for n in self.root.walk():
            for c in n.children:
                if c.id == node_id:
                    return n
        return None

    def definition_of(self, node: AssemblyNode) -> PartDefinition | None:
        if node.definition_id is None:
            return None
        return self.definitions.get(node.definition_id)

    def instances(self, start: AssemblyNode | None = None, visible_only: bool = False) -> list[InstanceView]:
        out: list[InstanceView] = []

        def rec(n: AssemblyNode, trsf: list[float], path: list[str]) -> None:
            if visible_only and not n.visible:
                return
            world = occ.multiply(trsf, n.transform)
            p = path + [n.id]
            if n.definition_id is not None:
                d = self.definitions.get(n.definition_id)
                if d is not None:
                    out.append(InstanceView(n, d, world, p))
            for c in n.children:
                rec(c, world, p)

        start = start or self.root
        rec(start, self._world_of_parent(start), [])
        return out

    def _world_of_parent(self, node: AssemblyNode) -> list[float]:
        chain = []
        cur = self.parent_of(node.id)
        while cur is not None:
            chain.append(cur)
            cur = self.parent_of(cur.id)
        t = list(occ.IDENTITY)
        for n in reversed(chain):
            t = occ.multiply(t, n.transform)
        return t

    def instances_of_definition(self, def_id: str) -> list[AssemblyNode]:
        return [n for n in self.root.walk() if n.definition_id == def_id]

    def path_names(self, node_id: str) -> list[str]:
        names = []
        cur = self.find_node(node_id)
        while cur is not None:
            names.append(cur.name)
            cur = self.parent_of(cur.id)
        return list(reversed(names))

    # --- editing ----------------------------------------------------------
    def add_definition(self, name: str, shape: TopoDS_Shape, **kw) -> PartDefinition:
        d = PartDefinition(id=new_id(), name=name, shape=shape, **kw)
        self.definitions[d.id] = d
        return d

    def add_instance(self, parent: AssemblyNode, definition: PartDefinition, name: str | None = None,
                     transform: list[float] | None = None) -> AssemblyNode:
        n = AssemblyNode(id=new_id(), name=name or definition.name, definition_id=definition.id,
                         transform=list(transform or occ.IDENTITY))
        parent.children.append(n)
        return n

    def add_part(self, name: str, shape: TopoDS_Shape, parent: AssemblyNode | None = None,
                 transform: list[float] | None = None, **kw) -> AssemblyNode:
        d = self.add_definition(name, shape, **kw)
        return self.add_instance(parent or self.root, d, name, transform)

    def add_assembly(self, name: str, parent: AssemblyNode | None = None,
                     transform: list[float] | None = None) -> AssemblyNode:
        n = AssemblyNode(id=new_id(), name=name, transform=list(transform or occ.IDENTITY))
        (parent or self.root).children.append(n)
        return n

    def remove_node(self, node_id: str) -> AssemblyNode:
        if node_id == self.root.id:
            raise DocumentError("Cannot remove the root assembly")
        parent = self.parent_of(node_id)
        if parent is None:
            raise DocumentError(f"Node {node_id} not found")
        node = next(c for c in parent.children if c.id == node_id)
        parent.children.remove(node)
        removed_ids = {n.id for n in node.walk()}
        for nid in removed_ids:
            self.thermal["power"].pop(nid, None)
        self.thermal["contacts"] = [
            c for c in self.thermal["contacts"]
            if c.get("a") not in removed_ids and c.get("b") not in removed_ids
        ]
        self.purge_unused_definitions()
        return node

    def purge_unused_definitions(self) -> None:
        used = {n.definition_id for n in self.root.walk() if n.definition_id}
        for k in list(self.definitions):
            if k not in used:
                del self.definitions[k]

    def move_node(self, node_id: str, new_parent_id: str) -> None:
        node = self.node(node_id)
        new_parent = self.node(new_parent_id)
        if not new_parent.is_assembly:
            raise DocumentError("Target is not an assembly")
        if any(n.id == new_parent_id for n in node.walk()):
            raise DocumentError("Cannot move a node into itself")
        old_parent = self.parent_of(node_id)
        assert old_parent is not None
        # keep world placement: new_local = inv(world(new_parent)) * world(old_parent) * local
        from tcad.utils.occ import list_to_trsf, trsf_to_list

        w_old = list_to_trsf(occ.multiply(self._world_of_parent(old_parent), old_parent.transform))
        w_new = list_to_trsf(occ.multiply(self._world_of_parent(new_parent), new_parent.transform))
        local = list_to_trsf(node.transform)
        node.transform = trsf_to_list(w_new.Inverted().Multiplied(w_old).Multiplied(local))
        old_parent.children.remove(node)
        new_parent.children.append(node)

    def duplicate_node(self, node_id: str) -> AssemblyNode:
        node = self.node(node_id)
        parent = self.parent_of(node_id) or self.root
        clone = AssemblyNode.from_dict(node.to_dict())
        for n in clone.walk():
            n.id = new_id()
        clone.name = node.name + " (copy)"
        parent.children.append(clone)
        return clone

    def group_nodes(self, node_ids: list[str], name: str) -> AssemblyNode:
        if not node_ids:
            raise DocumentError("Nothing to group")
        parents = {self.parent_of(i).id for i in node_ids if self.parent_of(i)}
        if len(parents) != 1:
            raise DocumentError("Grouped nodes must share the same parent")
        parent = self.node(parents.pop())
        group = AssemblyNode(id=new_id(), name=name)
        for i in node_ids:
            n = self.node(i)
            parent.children.remove(n)
            group.children.append(n)
        parent.children.append(group)
        return group

    def make_instance_unique(self, node_id: str) -> PartDefinition:
        """Give an instance its own copy of the definition so that geometry
        edits do not propagate to the other instances."""
        node = self.node(node_id)
        d = self.definition_of(node)
        if d is None:
            raise DocumentError("Node is not a part instance")
        if len(self.instances_of_definition(d.id)) == 1:
            return d
        nd = d.clone(new_identity=True)
        nd.name = d.name
        self.definitions[nd.id] = nd
        node.definition_id = nd.id
        return nd

    def set_definition_shape(self, def_id: str, shape: TopoDS_Shape) -> None:
        if shape is None or shape.IsNull():
            raise DocumentError("Refusing to store a null shape")
        self.definitions[def_id].shape = shape

    # --- snapshot for undo/redo ----------------------------------------------
    def snapshot(self) -> dict:
        return {
            "name": self.name,
            "units": self.units,
            "definitions": {k: v.clone() for k, v in self.definitions.items()},
            "root": AssemblyNode.from_dict(self.root.to_dict()),
            "thermal": copy.deepcopy(self.thermal),
            "metadata": copy.deepcopy(self.metadata),
        }

    def restore(self, snap: dict) -> None:
        self.name = snap["name"]
        self.units = snap["units"]
        self.definitions = {k: v.clone() for k, v in snap["definitions"].items()}
        self.root = AssemblyNode.from_dict(snap["root"].to_dict())
        self.thermal = copy.deepcopy(snap["thermal"])
        self.metadata = copy.deepcopy(snap["metadata"])

    # --- statistics -------------------------------------------------------------
    def statistics(self) -> dict:
        insts = self.instances()
        n_faces = n_edges = n_solids = 0
        total_volume = 0.0
        total_area = 0.0
        for iv in insts:
            s = iv.definition.shape
            n_faces += len(occ.faces(s))
            n_edges += len(occ.edges(s))
            n_solids += len(occ.solids(s))
            total_volume += occ.volume(s)
            total_area += occ.area(s)
        return {
            "components": len(insts),
            "definitions": len(self.definitions),
            "solids": n_solids,
            "faces": n_faces,
            "edges": n_edges,
            "volume": total_volume,
            "area": total_area,
        }
