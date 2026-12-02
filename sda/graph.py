"""Foreign-key graph and join-path completion.

Problem (from milestone-2 feedback): top-k semantic retrieval returns the tables
a question *talks about*, but a correct SQL query also needs the *connector*
tables on the join path between them (e.g. suppliers -> product_suppliers ->
products -> order_items -> returns). Connector tables are rarely semantically
similar to the question, so they are missed.

Solution: treat the schema as an undirected graph (tables = nodes, FK
constraints = edges). Retrieval only has to find the *anchor* tables; we then
add the minimal set of tables that connects them, i.e. an approximate Steiner
tree (Kou-Markowsky-Berman 2-approximation):
    1. shortest path between every pair of anchors (BFS, unit weights)
    2. minimum spanning tree over the anchors' metric closure
    3. union of the paths of the MST edges
The added tables are exactly the bridge tables a JOIN needs. Anchors that are
farther than `max_hops` from every other anchor are left unconnected (they are
usually retrieval noise, and connecting them would drag in long chains).
"""
from __future__ import annotations

import heapq
from collections import deque

from sda.schema import Schema


class SchemaGraph:
    def __init__(self, schema: Schema):
        self.adj: dict[str, set[str]] = {t: set() for t in schema.tables}
        for fk in schema.foreign_keys:
            if fk.table in self.adj and fk.ref_table in self.adj and fk.table != fk.ref_table:
                self.adj[fk.table].add(fk.ref_table)
                self.adj[fk.ref_table].add(fk.table)

    def shortest_path(self, src: str, dst: str) -> list[str] | None:
        if src == dst:
            return [src]
        prev = {src: None}
        q = deque([src])
        while q:
            u = q.popleft()
            for v in sorted(self.adj.get(u, ())):  # sorted -> deterministic tie-breaking
                if v not in prev:
                    prev[v] = u
                    if v == dst:
                        path = [v]
                        while prev[path[-1]] is not None:
                            path.append(prev[path[-1]])
                        return path[::-1]
                    q.append(v)
        return None

    def cheapest_path(self, src: str, dst: str, node_cost: dict[str, float]) -> list[str] | None:
        """Dijkstra where entering node v costs 1 + node_cost[v] (node_cost in [0, 1])."""
        dist, prev, heap = {src: 0.0}, {src: None}, [(0.0, src)]
        while heap:
            d, u = heapq.heappop(heap)
            if u == dst:
                path = [u]
                while prev[path[-1]] is not None:
                    path.append(prev[path[-1]])
                return path[::-1]
            if d > dist[u]:
                continue
            for v in sorted(self.adj.get(u, ())):
                nd = d + 1.0 + node_cost.get(v, 1.0)
                if nd < dist.get(v, float("inf")):
                    dist[v], prev[v] = nd, u
                    heapq.heappush(heap, (nd, v))
        return None

    def steiner_tree(self, anchors: list[str], max_hops: int = 4,
                     node_cost: dict[str, float] | None = None) -> tuple[set[str], list[list[str]]]:
        """Return (tables, join_paths) connecting the anchors.

        With node_cost (score-aware variant), bridge tables that are more relevant to the
        question are cheaper, so among equally short join paths the relevant one wins and
        semantically unrelated shortcut tables are avoided.
        """
        anchors = [a for a in dict.fromkeys(anchors) if a in self.adj]
        if len(anchors) <= 1:
            return set(anchors), []
        paths = {}
        for i, a in enumerate(anchors):
            for b in anchors[i + 1:]:
                p = self.cheapest_path(a, b, node_cost) if node_cost else self.shortest_path(a, b)
                if p is not None and len(p) - 1 <= max_hops:
                    paths[(a, b)] = p
        # Prim's MST over the metric closure; components that cannot be reached stay separate
        nodes = set(anchors)
        in_tree, used_paths = {anchors[0]}, []
        while True:
            best = None
            for (a, b), p in paths.items():
                if (a in in_tree) != (b in in_tree):
                    if best is None or len(p) < len(best):
                        best = p
            if best is None:
                remaining = [a for a in anchors if a not in in_tree]
                if not remaining:
                    break
                in_tree.add(remaining[0])  # start a new component
                continue
            used_paths.append(best)
            in_tree.update((best[0], best[-1]))
            nodes.update(best)
        return nodes, used_paths

    def expand_one_hop(self, tables: set[str]) -> set[str]:
        out = set(tables)
        for t in tables:
            out |= self.adj.get(t, set())
        return out
