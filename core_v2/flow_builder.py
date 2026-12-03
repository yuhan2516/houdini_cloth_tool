# -*- coding: utf-8 -*-
"""Non-destructive node-flow helpers for the v2 tool."""

try:
    import hou
except Exception:  # pragma: no cover - exercised outside Houdini.
    hou = None


class FlowPatchResult(object):
    def __init__(self, node=None, created=False, connected=False, preserved=False):
        self.node = node
        self.created = created
        self.connected = connected
        self.preserved = preserved


def ensure_child_sop_node_preserve_input(parent, type_name, node_name, input_node,
                                         position=None, force_repair=False):
    """Create a SOP node without overwriting artist-edited input wiring.

    Existing nodes are only rewired when their first input is empty, already the
    expected upstream, or ``force_repair`` is True.
    """
    if hou is None or parent is None or not type_name or not node_name:
        return FlowPatchResult()

    node = parent.node(node_name)
    created = False
    if node is not None and not _node_type_matches(node, type_name):
        return FlowPatchResult(node=node, preserved=True)
    if node is None:
        try:
            node = parent.createNode(type_name, node_name)
            created = True
        except Exception:
            return FlowPatchResult()

    connected = _connect_first_input_safely(
        node,
        input_node,
        force_repair=force_repair,
        node_was_created=created,
    )
    if created and position is not None:
        try:
            node.setPosition(position)
        except Exception:
            pass
    return FlowPatchResult(
        node=node,
        created=created,
        connected=connected,
        preserved=(not connected and not created),
    )


def _connect_first_input_safely(node, input_node, force_repair=False,
                                node_was_created=False):
    if node is None or input_node is None:
        return False
    try:
        current = node.input(0)
    except Exception:
        current = None
    should_connect = (
        force_repair
        or node_was_created
        or current is None
        or current == input_node
    )
    if not should_connect:
        return False
    try:
        node.setInput(0, input_node)
        return True
    except Exception:
        return False


def _node_type_matches(node, type_name):
    if node is None:
        return False
    try:
        node_type_name = node.type().name()
    except Exception:
        return False
    return node_type_name == type_name or node_type_name.split("::", 1)[0] == type_name

