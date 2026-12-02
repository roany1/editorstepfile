"""Document model, assembly editing, undo/redo, transactions, checkpoints."""
import pytest

from tcad.core.history import HistoryManager
from tcad.core.model import Document, DocumentError
from tcad.geometry import primitives as P
from tcad.utils import occ


def test_delete_undo_redo(demo):
    h = HistoryManager(demo)
    lid = next(n for n in demo.root.walk() if n.name == "Lid")
    with h.transaction("delete", [lid.id]):
        demo.remove_node(lid.id)
    assert demo.find_node(lid.id) is None
    h.undo()
    assert demo.find_node(lid.id) is not None
    h.redo()
    assert demo.find_node(lid.id) is None


def test_failed_operation_rolls_back(demo):
    h = HistoryManager(demo)
    n0 = len(demo.instances())
    with pytest.raises(RuntimeError):
        with h.transaction("broken"):
            demo.remove_node(demo.root.children[0].id)
            raise RuntimeError("simulated OCCT failure")
    assert len(demo.instances()) == n0
    assert h.log[-1].status == "failed" and not h.can_undo()


def test_checkpoint_and_restore_original(demo):
    h = HistoryManager(demo)
    h.mark_original()
    h.checkpoint("cp1")
    with h.transaction("del"):
        demo.remove_node(demo.root.children[-1].id)
    h.rollback("cp1")
    assert len(demo.instances()) == 29
    with h.transaction("del2"):
        demo.remove_node(demo.root.children[0].id)
    h.restore_original()
    assert len(demo.instances()) == 29


def test_make_instance_unique_isolates_edit(demo):
    fans = [n for n in demo.root.walk() if n.name.startswith("Fan_")]
    d = demo.make_instance_unique(fans[0].id)
    d.shape = P.box(1, 1, 1)
    assert demo.definition_of(fans[1]).shape is not d.shape
    assert len(demo.definitions) == 15


def test_shared_definition_edit_propagates(demo):
    fans = [n for n in demo.root.walk() if n.name.startswith("Fan_")]
    demo.definition_of(fans[0]).shape = P.box(1, 1, 1)
    assert occ.volume(demo.definition_of(fans[1]).shape) == pytest.approx(1.0)


def test_move_keeps_world_position(demo):
    cpu = next(n for n in demo.root.walk() if n.name == "CPU")
    before = occ.bounding_box(next(iv for iv in demo.instances() if iv.node.id == cpu.id).world_shape).center
    demo.move_node(cpu.id, demo.root.id)
    after = occ.bounding_box(next(iv for iv in demo.instances() if iv.node.id == cpu.id).world_shape).center
    assert before == pytest.approx(after, abs=1e-9)


def test_group_duplicate_and_errors(demo):
    hw = next(n for n in demo.root.walk() if n.name == "Hardware")
    ids = [c.id for c in hw.children[:3]]
    g = demo.group_nodes(ids, "G")
    assert len(g.children) == 3
    dup = demo.duplicate_node(g.id)
    assert {n.id for n in dup.walk()}.isdisjoint({n.id for n in g.walk()})
    with pytest.raises(DocumentError):
        demo.remove_node(demo.root.id)
    with pytest.raises(DocumentError):
        demo.move_node(g.id, g.children[0].id)


def test_remove_cleans_thermal_data(demo):
    from tcad.thermal import power

    cpu = next(n for n in demo.root.walk() if n.name == "CPU")
    power.assign(demo, cpu.id, 10.0)
    demo.remove_node(cpu.id)
    assert cpu.id not in demo.thermal["power"]
