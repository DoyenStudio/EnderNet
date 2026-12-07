# coding=utf-8
"""网络查看器：每个玩家一份临时订阅，只读拓扑，从不改它。"""
import time

from ...common.cable_shapes import PART_PANEL, enter
from ...common.channels.network_view import ACTION_VIEW, parse_request
from ...common.definitions import NETWORK_VISUALIZER_ID
from ...common.identity import PartKey
from ..devices.cable_intents import IntentResult
from ..runtime import ChangeKind
from .view_graph import host

UPDATE_SECONDS = 0.2
#: 结构没变时多久刷一次颜色（每台设备的颜色要算一次设备状态，比结构贵）。
COLOR_SECONDS = 1.0
LEASE_SECONDS = 5.0
#: 持续观察期间允许离目标节点的最大水平/三维距离（格），超距自动关闭订阅防跨图远程窥探。
MAX_VIEW_DISTANCE = 64.0


class Selection(object):
    def __init__(self, session, key, record, face, now, last_publish=None):
        self.session = session
        self.key = key
        self.ref = record.ref
        self.face = face
        self.revision = 0
        self.expires = now + LEASE_SECONDS
        self.last_publish = (now - UPDATE_SECONDS) if last_publish is None else last_publish
        self.dirty = True
        self.keys = set()
        #: `keys` 所在的整方块位置，重建时一并算好，`observe` 直接查。
        self.hosts = set()
        self.last_colors = now - COLOR_SECONDS
        self.content = None


class NetworkViewer(object):
    def __init__(self, graph, intents, players, publish=None, alive=None, now=None,
                 max_view_distance=MAX_VIEW_DISTANCE):
        self.graph = graph
        self.intents = intents
        self.players = players
        self.publish = publish if publish is not None else lambda player, data: None
        self.alive = alive if alive is not None else lambda player: True
        self.now = now if now is not None else time.time
        self.max_view_distance = float(max_view_distance)
        self.sessions = {}
        self._selecting = {}
        #: 每玩家上次成功发布时间：重建 Selection 时沿用，防止高频发 select 绕过 0.2s 节流。
        self._last_publish_at = {}
        self.stats = {"published": 0, "built": 0, "rejected": 0}
        intents.register(ACTION_VIEW, self._selected, lambda item: item == NETWORK_VISUALIZER_ID,
                         any_block=True, needs_hit=False)
        graph.topology.add_listener(self.mark_dirty)
        graph.admission.add_listener(self.mark_dirty)

    def receive(self, player, payload):
        if not player:
            return
        try:
            session, action, intent = parse_request(payload)
        except (ValueError, TypeError, KeyError):
            self.stats["rejected"] += 1
            return
        current = self.sessions.get(player)
        if action == "close":
            if current is not None and current.session == session:
                self.close(player)
        elif action == "keepalive":
            if current is not None and current.session == session:
                current.expires = self.now() + LEASE_SECONDS
        else:
            self.close(player)
            self._selecting[player] = session
            try:
                result = self.intents.handle(player, intent)
            finally:
                self._selecting.pop(player, None)
            if not result.ok:
                self.stats["rejected"] += 1
                self.publish(player, {"session": session, "revision": 1, "dimension": 0,
                                      "clear": True, "nodes": [], "edges": [],
                                      "message": result.message or "无法查看该节点，请重新点击"})

    def _selected(self, context):
        session = self._selecting.get(context.player_id)
        record = context.record
        if session is None or record is None or not self.alive(context.player_id):
            return IntentResult(False, "viewer_invalid_target")
        # A remote camera may be behind the player, but must still be near them.
        if not self.intents.reach(context.intent.origin, context.position):
            return IntentResult(False, "viewer_invalid_ray")
        key = record.node_key
        face = context.face
        if self.graph.definitions.has_face_data(record.device_id):
            if context.hit is None:
                return IntentResult(False, "viewer_missed")
            if context.hit.part == PART_PANEL:
                key = PartKey(key, context.hit.face)
        else:
            hit = enter(((0, 0, 0), (1, 1, 1)), context.intent.local_origin(), context.intent.direction)
            if hit is None:
                return IntentResult(False, "viewer_missed")
            # Trust the actual ray intersection, not the client's claimed face.
            face = hit[1] or face
        now = self.now()
        prev_publish = self._last_publish_at.get(context.player_id)
        self.sessions[context.player_id] = Selection(
            session, key, record, face, now, last_publish=prev_publish
        )
        self.advance()
        return IntentResult(True, "viewer_selected")

    def mark_dirty(self, *unused):
        for selection in self.sessions.values():
            selection.dirty = True

    def observe(self, change):
        for player, selection in list(self.sessions.items()):
            if (change.kind == ChangeKind.PART_DETACHED
                    and isinstance(selection.key, PartKey)
                    and selection.key.node_key == change.node_key and selection.key.slot == change.detail):
                self.close(player)
            elif change.node_key in selection.hosts or change.node_key == host(selection.key):
                selection.dirty = True

    def _within_view_distance(self, player, node_key):
        pos_fn = getattr(self.players, "position_of", None)
        if not callable(pos_fn):
            return True
        try:
            pos = pos_fn(player)
        except Exception:
            return False
        if pos is None:
            return False
        dx = float(pos[0]) - (float(node_key.x) + 0.5)
        dy = float(pos[1]) - (float(node_key.y) + 0.5)
        dz = float(pos[2]) - (float(node_key.z) + 0.5)
        return (dx * dx + dy * dy + dz * dz) <= (self.max_view_distance * self.max_view_distance)

    def advance(self):
        now = self.now()
        for player, selection in list(self.sessions.items()):
            anchor_key = host(selection.key)
            dimension = anchor_key.dimension
            if (now >= selection.expires or not self.alive(player)
                    or self.players.held_item_of(player) != NETWORK_VISUALIZER_ID
                    or self.players.dimension_of(player) != dimension
                    or not self._within_view_distance(player, anchor_key)
                    or self.graph.registry.get_by_ref(selection.ref) is None
                    or not self.graph.exists(selection.key)):
                self.close(player)
                continue
            if now - selection.last_publish < UPDATE_SECONDS:
                continue
            if selection.dirty:
                nodes, edges, message, keys = self.graph.build(
                    selection.key, selection.face, dimension, selection.keys)
                self.stats["built"] += 1
                selection.keys = keys
                selection.hosts = set(host(k) for k in keys)
                selection.dirty = False
                selection.last_colors = now
            elif now - selection.last_colors < COLOR_SECONDS:
                continue
            else:
                nodes, edges, message = selection.content
                nodes = self.graph.refresh_colors(selection.key, selection.face, nodes, selection.keys)
                selection.last_colors = now
            selection.last_publish = now
            self._last_publish_at[player] = now
            content = (nodes, edges, message)
            if selection.content == content:
                continue
            selection.content = content
            selection.revision += 1
            self.publish(player, {"session": selection.session, "revision": selection.revision,
                                  "dimension": dimension, "clear": False,
                                  "nodes": nodes, "edges": edges, "message": message})
            self.stats["published"] += 1

    def close(self, player, *unused):
        selection = self.sessions.pop(player, None)
        if selection is not None:
            self.publish(player, {"session": selection.session, "revision": selection.revision + 1,
                                  "dimension": host(selection.key).dimension, "clear": True,
                                  "nodes": [], "edges": [], "message": ""})

    def forget_player(self, player):
        self.close(player)
        self._last_publish_at.pop(player, None)

    def shutdown(self):
        for player in list(self.sessions):
            self.close(player)
        self._selecting.clear()
        self._last_publish_at.clear()

    def diagnostics(self):
        return dict(self.stats, subscriptions=len(self.sessions))
