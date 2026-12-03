"""Fast, drawing-specific deformation of the previous exact tessellation.

The preview changes vertex positions at fixed connectivity. Its coordinates
are never used for STEP export: the solid builders compute all intersections.
"""
from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class LiveControl:
    key: str
    label: str
    unit: str
    minimum: float
    maximum: float
    step: float
    description: str


def _roles(spec):
    fields = spec["parameters"]
    aliases = {
        "head": ("head_length", "头管长度"),
        "gap": ("dropout_gap", "dropout_spacing", "rear_spacing", "后叉开档"),
        "bb": ("bb_width", "五通宽度"),
        "seat": ("seat_length", "中管长度"),
        "bore": ("head_bore", "head_id", "头管内径"),
    }
    return {role: next(k for k in names if k in fields)
            for role, names in aliases.items() if any(k in fields for k in names)}


def controls_for(spec, parameters=None):
    """Nominal dimensions establish the slider travel across exact recomputes."""
    nominal = spec["parameters"]
    current = parameters or nominal
    ranges = {
        "head": ("头管轴向长度", -8, 25, 0.5, "沿原图的头管轴线移动端面。"),
        "gap": ("后叉净开档", -8, 12, 0.5, "两片勾爪对称移动，左右后叉跟随展开。"),
        "bb": ("五通壳宽", -4, 10, 0.5, "沿五通轴线移动外侧端面。"),
        "seat": ("中管轴向长度", -8, 25, 0.5, "中管顶部和夹环沿座管轴线联动。"),
        "bore": ("头管内径", -4, 2, 0.1, "仅改变内孔，保留外径。"),
    }
    controls = []
    for role, key in _roles(spec).items():
        label, low, high, step, desc = ranges[role]
        base = nominal[key]
        lo, hi = max(0.1, base + low), base + high
        if role == "bore":
            outside = current.get("head_od", current.get("头管外径", 34.))
            hi = min(hi, outside - 0.5)
        if role == "seat" and "seat_ream_depth" in current:
            lo = max(lo, current["seat_ream_depth"] + 0.5)
        controls.append(LiveControl(key, label, "mm", min(lo, current[key]),
                                    max(hi, current[key]), step, desc))
    return controls


def _xz(value):
    return np.array([value[0], 0., value[1]], dtype=float)


def _unit(v):
    return v / np.linalg.norm(v)


def _head_axis(spec):
    if spec["builder"] != "new_drawing":
        from catalog_live_geometry import head_axis
        return head_axis(spec)
    geometry=spec["geometry"]
    start,end=map(_xz,(geometry["head_bottom"],geometry["head_top"]))
    return start,_unit(end-start)


def _part_role(name):
    n = name.lower()
    if n in ("head tube", "头管", "前头管"):
        return "head"
    if n in ("bottom bracket shell", "bottom bracket", "五通轴套", "五通外壳"):
        return "bb"
    if "五通双孔连接板" in n:
        return "bb_plate"
    if "静态转轴" in n:
        return "bb_axle"
    if any(s in n for s in ("dropout", "后叉片", "后勾爪", "后钩爪", "勾爪板", "钩爪", "开口尾片")):
        return "dropout"
    if "桥" in n or "bridge" in n:
        return "bridge"
    if "刹车柱" in n:
        return "brake_post"
    if (("clamp" in n and "slot" not in n) or n == "slotted clamp and stamped ears"
            or "座管夹" in n):
        return "clamp"
    if n in ("seat tube with clamp slot", "座管 · 分级内孔"):
        return "seat"
    if "cable" in n or "导" in n or "线" in n or "耳" in n or "安装" in n or "座" in n:
        return "accessory"
    if "chain stay" in n or "下叉" in n or "下后叉" in n:
        return "chain"
    if "seat stay" in n or "上叉" in n or "上后叉" in n:
        return "rear_upper"
    return ""


def _project_response(verts, path, factors):
    """Piecewise centreline response at nearest projected station; same translation
    for both sides of a local section instead of stretching the section width."""
    path = np.asarray(path, float)[:, [0, 2]]
    factors = np.asarray(factors, float)
    query = verts[:, [0, 2]]
    best = np.full(len(query), np.inf)
    weight = np.zeros(len(query))
    for i, (a, b) in enumerate(zip(path, path[1:])):
        d = b-a
        length2 = d @ d
        if length2 < 1e-10:
            continue
        t = np.clip(np.sum((query-a)*d, axis=1)/length2, 0., 1.)
        dist2 = np.sum((query-a-t[:, None]*d)**2, axis=1)
        use = dist2 < best
        best[use] = dist2[use]
        weight[use] = factors[i] + (factors[i+1]-factors[i])*t[use]
    return weight


class MorphPreview:
    """Cache the affine per-mm response fields once, on the exact mesh's topology."""
    def __init__(self, spec, base_parameters, mesh):
        self.base = dict(spec["parameters"], **base_parameters)
        self.points0 = [np.ascontiguousarray(p["vertices"],dtype=np.float64)
                        for p in mesh["parts"]]
        self.responses = {}
        roles = _roles(spec)
        head_origin, head_axis = _head_axis(spec)
        geometry = spec.get("geometry", {})
        seat_axis = (_unit(_xz(geometry.get("seat_end", geometry.get("seat_top"))))
                     if "seat" in roles else None)
        for i,(part,v) in enumerate(zip(mesh["parts"],self.points0)):
            name=part["name"]
            role=_part_role(name)
            side=float(np.sign(np.mean(v[:,1]))) if len(v) else 0.
            if spec["builder"]=="new_drawing":
                # Use the submitted member role and actual side-view stations, even
                # for model-authored labels that contain no catalogue terminology.
                words=name.split(" ",1)
                if len(words)==2 and words[0].isdigit() and 0<int(words[0])<=len(spec["members"]):
                    member=spec["members"][int(words[0])-1]
                    if member["role"] in ("chainstay","seatstay"):
                        path=np.array([_xz(p) for p in member["path"]])
                        rear=_xz(geometry["rear_axle"])
                        if np.linalg.norm(path[0]-rear)<np.linalg.norm(path[-1]-rear):
                            path=path[::-1]
                        distance=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(path,axis=0),axis=1))]
                        fraction=_project_response(v,path,distance/distance[-1])
                        field=np.zeros_like(v)
                        field[:,1]=side*fraction/2.
                        self._response(roles["gap"],i,field)
                        if member["role"]=="chainstay":
                            field=np.zeros_like(v)
                            field[:,1]=side*(1.-fraction)/2.
                            self._response(roles["bb"],i,field)
                    continue
            self._add_part(spec, roles, role, name, side, i, v,
                           head_origin, head_axis, seat_axis)

    def _response(self, key, index, coords):
        self.responses.setdefault(key, []).append((index, np.asarray(coords,dtype=np.float64)))

    def _add_part(self,spec,keys,role,name,side,i,v,head_origin,axis,seat_axis):
        def add(key,coords):
            self._response(keys[key],i,coords)
        def lateral(weight):
            weight=np.broadcast_to(np.asarray(weight),len(v))
            result=np.zeros_like(v)
            result[:,1]=weight
            return result
        if role == "head":
            offset=v-head_origin
            t=np.sum(offset*axis,axis=1)
            add("head",np.clip(t/self.base[keys["head"]],0,1)[:,None]*axis)
            radial=offset-t[:,None]*axis
            radius=np.linalg.norm(radial,axis=1)
            bore=self.base[keys["bore"]]
            # Only vertices on the original inner cylindrical wall respond.
            outside=self.base.get("head_od",self.base.get("头管外径",34.))
            inner=np.abs(radius-bore/2)<np.abs(radius-outside/2)
            field=np.zeros_like(v)
            field[inner]=radial[inner]/(2*radius[inner,None])
            add("bore",field)
        elif role in ("bb","bb_axle"):
            width=self.base[keys["bb"]]
            # A drilled mounting hole in the shell stays at its own surveyed Y.
            # The exact BB generator changes just its end planes.
            ends=np.abs(np.abs(v[:,1])-width/2)<.02
            add("bb",lateral(np.where(ends,np.sign(v[:,1])/2,0.)))
        elif role == "bb_plate":
            add("bb",lateral(side/2))
        elif role=="dropout":
            add("gap",lateral(side/2))
        elif spec["builder"] != "new_drawing":
            from catalog_live_geometry import add_part
            add_part(spec,self.base,keys,role,name,side,v,seat_axis,add,lateral)

    def points(self,parameters):
        """Return arrays in original part order, without modifying the reference."""
        result=list(self.points0)
        adjusted=set()
        for key,actions in self.responses.items():
            delta=float(parameters.get(key,self.base[key]))-self.base[key]
            if delta==0:
                continue
            if not math.isfinite(delta):
                raise ValueError("尺寸必须是有限数值")
            for i,response in actions:
                if i not in adjusted:
                    result[i]=result[i].copy()
                    adjusted.add(i)
                result[i]+=delta*response
        return result
