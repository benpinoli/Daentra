import math
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import osmium
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

from .coverage import canonical, digest_of

SPEED_METERS_PER_SECOND = 4800 / 3600
SNAP_LIMIT = 250
HIGHWAYS = frozenset({
    "primary", "primary_link", "secondary", "secondary_link", "tertiary", "tertiary_link",
    "residential", "living_street", "unclassified", "service", "pedestrian", "footway",
    "path", "track", "steps", "cycleway", "corridor",
})


@dataclass(frozen=True)
class Projection:
    lon: float
    lat: float

    def point(self, lon, lat):
        delta = (lon - self.lon + 540) % 360 - 180
        return (delta * 111195 * math.cos(math.radians(self.lat)), (lat - self.lat) * 111195)


class WalkNetwork(osmium.SimpleHandler):
    def __init__(self, path, area_points, buffer_meters, graph_cache=None, source_digest=None):
        super().__init__()
        self.projection = Projection(*area_points[0])
        xy = np.asarray([self.projection.point(*coords) for coords in area_points])
        if max(np.ptp(xy, axis=0)) > 400_000:
            raise ValueError("Build separate regional street networks for areas wider than 400 km")
        self.low = xy.min(axis=0) - buffer_meters
        self.high = xy.max(axis=0) + buffer_meters
        cache_file = None
        if graph_cache is not None and source_digest:
            key = digest_of(canonical(["walking-v1", source_digest, area_points[0], self.low.tolist(), self.high.tolist()]))
            cache_file = graph_cache / f"{key}.npz"
        if cache_file and cache_file.exists():
            with np.load(cache_file, allow_pickle=False) as saved:
                self.points = saved["points"]
                size = len(self.points)
                self.graph = csr_matrix((saved["costs"], saved["columns"], saved["pointers"]), shape=(size, size))
        else:
            self.build(path)
            if cache_file:
                self.save(cache_file)
        self.reverse = self.graph.T.tocsr()
        self.tree = cKDTree(self.points)

    def build(self, path):
        self.nodes = {}
        self.points = []
        self.edges = {}
        self.apply_file(str(path), locations=True, idx="flex_mem")
        if not self.edges:
            raise ValueError("The OSM extract did not contain walkable streets in the selected region")
        edge_data = [(*key, value) for key, value in self.edges.items()]
        rows, columns, lengths = np.asarray(edge_data).T
        n = len(self.points)
        self.graph = csr_matrix((lengths, (rows.astype(int), columns.astype(int))), shape=(n, n))
        del self.edges, self.nodes

    def save(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            np.savez_compressed(output, points=self.points, costs=self.graph.data,
                                columns=self.graph.indices, pointers=self.graph.indptr)
        try:
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    def way(self, way):
        tags = way.tags
        foot = tags.get("foot")
        if foot in {"no", "private", "use_sidepath"}:
            return
        if tags.get("highway") not in HIGHWAYS and foot not in {"yes", "designated", "permissive"}:
            return
        if tags.get("access") in {"no", "private"} and foot not in {"yes", "designated", "permissive"}:
            return
        if tags.get("highway") in {"construction", "proposed", "motorway", "motorway_link"}:
            return
        direction = tags.get("oneway:foot")
        previous = None
        for node in way.nodes:
            if not node.location.valid():
                previous = None
                continue
            point = self.projection.point(node.lon, node.lat)
            if not (self.low[0] <= point[0] <= self.high[0] and self.low[1] <= point[1] <= self.high[1]):
                previous = None
                continue
            if previous is not None and previous[0] != node.ref:
                left = self.index(*previous)
                right = self.index(node.ref, point)
                cost = max(0.05, math.dist(previous[1], point) / SPEED_METERS_PER_SECOND)
                if direction != "-1":
                    self.edges[left, right] = min(cost, self.edges.get((left, right), cost))
                if direction not in {"yes", "1", "true"}:
                    self.edges[right, left] = min(cost, self.edges.get((right, left), cost))
            previous = (node.ref, point)

    def index(self, node, point):
        if node not in self.nodes:
            self.nodes[node] = len(self.points)
            self.points.append(point)
        return self.nodes[node]

    def snap(self, points, maximum=SNAP_LIMIT):
        if not points:
            return []
        distances, indices = self.tree.query([self.projection.point(*point) for point in points],
                                             distance_upper_bound=maximum)
        return [(int(index), meter / SPEED_METERS_PER_SECOND) if math.isfinite(meter) else None
                for index, meter in zip(indices, distances, strict=True)]

    def links(self, starts, targets, limit, reverse=False):
        result = [[] for _ in starts]
        target_indices = np.array([i for i, target in enumerate(targets) if target is not None], dtype=int)
        if not target_indices.size:
            return result
        target_nodes, target_offsets = zip(*(targets[i] for i in target_indices), strict=True)
        unique = {}
        for index, snap in enumerate(starts):
            if snap is not None:
                unique.setdefault(snap[0], []).append((index, snap[1]))
        nodes = list(unique)
        graph = self.reverse if reverse else self.graph
        batch = max(1, min(24, 2_000_000 // len(self.points)))
        for cursor in range(0, len(nodes), batch):
            subset = nodes[cursor:cursor + batch]
            costs = dijkstra(graph, indices=subset, limit=limit)[:, target_nodes] + target_offsets
            for node, distances in zip(subset, costs, strict=True):
                for index, offset in unique[node]:
                    reachable = np.flatnonzero(distances <= limit - offset)
                    result[index] = [(int(target_indices[i]), math.ceil(distances[i] + offset)) for i in reachable]
        return result
