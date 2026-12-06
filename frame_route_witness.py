"""Check a point-constructed side path against a unique, placed native centerline."""
from collections import Counter
from itertools import groupby
import math

import numpy as np

from frame_agent_evidence import _edge_scope, _marked_axis, drawing_snapshot
from frame_choice_tools import _axis_routes


def _leaf_refs(ref):
    for key in ("midpoint", "intersection"):
        if key in ref:
            yield from ref[key]
            return
    yield ref


def _native_polyline(row):
    if "cos_axis_xy" not in row:
        return np.array([row["start_xy"], row["end_xy"]], dtype=float)
    start, sweep = row["start_parameter_rad"], row["sweep_rad"]
    steps = max(8, math.ceil(abs(sweep) / math.radians(2)))
    t = np.linspace(start, start + sweep, steps + 1)[:, None]
    return np.asarray(row["center_xy"]) + np.cos(t)*row["cos_axis_xy"] + np.sin(t)*row["sin_axis_xy"]


def _max_distance(samples, path):
    """Densify straight spans too: extrema need not occur at their endpoints."""
    delta = np.diff(path, axis=0)
    squared = np.maximum(np.sum(delta*delta, axis=1), 1e-16)
    maximum = 0.
    for fraction in np.linspace(0, 1, 9):
        stations = samples[:-1] + fraction*np.diff(samples, axis=0)
        for offset in range(0, len(stations), 32):
            relative = stations[offset:offset+32, None, :] - path[:-1]
            along = np.clip(np.sum(relative*delta, axis=2)/squared, 0, 1)
            residual = relative - along[:, :, None]*delta
            maximum = max(maximum, np.max(np.min(np.sum(residual*residual, axis=2), axis=1)))
    return math.sqrt(maximum)


class RouteWitness:
    def __init__(self, path, src, origin, sign):
        self.path, self.src = path, src
        self.origin, self.direction = origin, np.array([sign, 1.])
        self.by_scope = None

    def _index(self):
        scan, rows = drawing_snapshot(self.path)
        self.by_scope = {}
        if not scan.get("complete_scan"):
            return
        self.repeats = Counter(row["handle"] for row in rows)
        groups = {}
        for row in rows:
            if _marked_axis(row):
                bounds = self.src.bounds
                if bounds:
                    x, y, right, top = row["bounds_xy"]
                    pad = .02/self.src.scale
                    if right<bounds[0]-pad or top<bounds[1]-pad or x>bounds[2]+pad or y>bounds[3]+pad:
                        continue
                groups.setdefault(_edge_scope(row), []).append(row)
        for scope, axes in groups.items():
            # A truncated search cannot establish uniqueness. On dense scopes retain
            # ordinary point-based submission; the evidence browser is still available.
            if len(axes)>3500:
                continue
            chains = _axis_routes(axes, .001/self.src.scale)
            routes = [[(i,0)] for i in range(len(axes))]
            routes.extend(row[0] for row in chains.values())
            indexed = []
            for route in routes:
                first, start = route[0]
                last, end = route[-1]
                a = axes[first]["end_xy" if start else "start_xy"]
                b = axes[last]["start_xy" if end else "end_xy"]
                indexed.append((a, b, [(axes[i], reverse) for i, reverse in route]))
            self.by_scope[scope] = indexed

    def check(self, member, spans):
        paths = zip(member["segments"], spans)
        for synthetic, group in groupby(paths, key=lambda item:item[0]["kind"] in ("arc3","points")):
            if not synthetic:
                continue
            if self.by_scope is None:
                self._index()
            run = list(group)
            for segment in run:
                self._compare(member["name"], [segment])
            if len(run)>1:
                self._compare(member["name"], run)

    def _compare(self, name, run):
        scopes = {_edge_scope(self.src.row(ref)) for s,_ in run for point in s["points"] for ref in _leaf_refs(point)}
        if len(scopes)!=1:
            return
        # Restore the exact WCS placement of the points validated by the resolver.
        fitted_segments = [np.asarray(pts)*self.direction/self.src.scale + self.origin for _,pts in run]
        fitted = np.concatenate([part[1:] if i else part for i,part in enumerate(fitted_segments)])
        near = .02/self.src.scale
        candidates = [chain for a,b,chain in self.by_scope.get(next(iter(scopes)), [])
                      if (math.dist(a, fitted[0])<=near and math.dist(b, fitted[-1])<=near
                          or math.dist(b, fitted[0])<=near and math.dist(a, fitted[-1])<=near)]
        if len(candidates)!=1:
            return
        chain = candidates[0]
        paths = []
        for row, reverse in chain:
            native = _native_polyline(row)
            if reverse:
                native = native[::-1]
            paths.append(native[1:] if paths else native)
        source = np.concatenate(paths)
        bounds = self.src.bounds
        if bounds and ((np.min(source,axis=0)<bounds[:2]).any() or (np.max(source,axis=0)>bounds[2:]).any()):
            return
        scale = self.src.scale
        length = float(np.linalg.norm(np.diff(source,axis=0), axis=1).sum())*scale
        # Include each circular tessellation's maximum possible chord sag.
        source_sag = max((np.linalg.norm([row["cos_axis_xy"], row["sin_axis_xy"]]) for row,_ in chain
                          if "cos_axis_xy" in row), default=0.)*(1-math.cos(math.radians(1)))
        fitted_sag = max((np.linalg.norm(np.diff(part,axis=0),axis=1).max() for (s,_),part in zip(run,fitted_segments)
                          if s["kind"]=="arc3"), default=0.)*.5*math.tan(math.radians(1.25))
        tolerance = max(1., .005*length) + (source_sag+fitted_sag)*scale
        deviation = max(_max_distance(source, fitted), _max_distance(fitted, source))*scale
        if deviation>tolerance:
            handles = ";".join(("-" if reverse else "") + r["handle"] +
                               (f"@{r.get('occurrence',0)}" if self.repeats[r["handle"]]>1 else "") for r,reverse in chain)
            raise ValueError(f"{name} 的选点路线与同端点的原生中心线沿程相差 {deviation:.2f} mm"
                             f"（判别容差 {tolerance:.2f} mm）。请核查同一视图的 {handles}，按实际线和弧提交。")
