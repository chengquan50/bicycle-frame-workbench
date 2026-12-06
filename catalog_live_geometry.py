"""Live preview rules for local calibrated model catalogues."""
import math

import numpy as np

from live_geometry import _project_response, _unit, _xz


def head_axis(spec):
    model = spec["id"]
    geometry = spec.get("geometry", {})
    if model == "ES-CTC-24237":
        anchor = _xz((371.52, 534.87))
    elif model.startswith("FRS-MTB"):
        anchor = _xz((373.416, 486.346) if model.endswith("241222") else (362.374, 525.267))
    elif "head" in geometry:
        start, end = map(_xz, geometry["head"])
        return start, _unit(end - start)
    else:
        start, end = _xz(geometry["head_bottom"]), _xz(geometry["head_top"])
        return start, _unit(end - start)
    radians = math.radians(71.)
    return anchor, _xz((math.cos(radians), -math.sin(radians)))


def _stay_path(spec, kind, side):
    """Derivative of section centre Y with respect to the net dropout gap, from
    exactly the station formulas used by the four B-Rep builders."""
    g = spec.get("geometry", {})
    bottom = kind == "chain"
    if spec["builder"] == "model_swka":
        raw = np.asarray(g["chainstay_paths" if bottom else "seatstay_paths"][0 if side>0 else 1], float)
        if len(raw)>3 and np.linalg.norm(raw[-1,:2]-raw[-2,:2])<2:
            raw = raw[:-1]
        return raw[:,[0,2,1]], raw[:,2] / 113.
    if spec["builder"] == "model_swkb":
        raw = np.asarray(g["lower_xyz" if bottom else "upper_xyz"], float)
        if raw[1,0]-raw[0,0]<2:
            raw = raw[1:]
        y=raw[:,1]
        weights = np.maximum(0.,(y-16)/40.5) if bottom else np.minimum(1.,y/56.5)
        return raw, weights*side/2.
    if spec["builder"] == "model_mtb":
        options = spec["stay_stations"]["chain" if bottom else "seat"]
        raw = next(np.asarray(a,float) for a in options if np.sign(np.mean(np.asarray(a)[:,1]))==side)
        weights=raw[:,1]/130.
        if not bottom:
            weights[-1]=side/2.
        return raw, weights
    if bottom:
        raw = [(-8,0,.37),(-315,0,14.45),(-378,0,17.34)]
    else:
        raw = [(-68.86-.9023*s,0.,199.98-.4311*s) for s in (0.,280.,348.)]
    return np.asarray(raw), np.array([0.,0.,side/2.])


def add_part(spec, base, keys, role, name, side, v, seat_axis, add, lateral):
    if role in ("chain","rear_upper"):
        path,factors=_stay_path(spec,role,side)
        add("gap",lateral(_project_response(v,path,factors)))
    elif role=="bridge":
        g=spec.get("geometry",{})
        if spec["builder"] == "model_mtb":
            spacing=base[keys["gap"]]
            if name=="下叉镂空横桥":
                # The plan-view drawing itself stretches in Y in chain_map.
                add("gap", lateral(v[:,1]/spacing))
            else:
                extent=np.max(np.abs(v[:,1]))
                ends=np.abs(np.abs(v[:,1])-extent)<.02
                add("gap",lateral(np.where(ends,v[:,1]/spacing,0.)))
        elif ((spec["builder"]=="model_swka" and "brake_loops" not in g)
                or name.startswith("后制动桥")):
            # Only ends follow the changing stay separation. Bore remains fixed.
            extent=np.max(np.abs(v[:,1]))
            if extent>.01:
                path,factors=_stay_path(spec,"rear_upper",1.)
                center=np.tile(np.mean(v,axis=0),(1,1))
                sensitivity=abs(_project_response(center,path,factors)[0])
                ends=np.abs(np.abs(v[:,1])-extent)<.02
                add("gap",lateral(np.where(ends,np.sign(v[:,1])*sensitivity,0.)))
    elif spec["builder"] == "model_mtb" and role=="brake_post":
        # Shoe ends and feet have different offsets on the developed view.
        susp=spec["id"].endswith("241222")
        base_x=-233.3 if susp else -246.9
        base_z=134.8 if susp else 174.6
        normal=_unit(_xz((-150.48,313.39) if susp else (-243.01,272.91)))
        line=np.asarray(spec["stay_stations"]["seat"][0],float)
        foot_width=abs(np.interp(base_x,line[::-1,0],line[::-1,1]))
        foot_z=np.interp(base_x,line[::-1,0],line[::-1,2])
        foot=_xz((base_x,foot_z))
        apex=_xz((base_x,base_z))+normal*27.
        weight=_project_response(v,[foot,apex],side*np.array([foot_width,41.])/130.)
        add("gap",lateral(weight))
    elif spec["builder"]=="model_mtb" and "导线座" in name and "后" in name:
        if "后上叉" in name or "后下叉" in name:
            # These sleeve axes are in XZ and their exact centre's Y follows
            # the drawing's sample_width(x) * spacing / 130.
            weight=(v[:,1].min()+v[:,1].max())/(2*base[keys["gap"]])
            add("gap",lateral(weight))
    elif spec["id"].endswith("180435") and name=="上段线管导环":
        # This guide is attached to the forward extension of the upper stay.
        path,factors=_stay_path(spec,"rear_upper",-1.)
        weight=_project_response(v.mean(axis=0,keepdims=True),path,factors)[0]
        add("gap",lateral(weight))
    elif "seat" in keys:
        if role=="clamp":
            add("seat",seat_axis)
        elif role=="seat":
            # Upper rim, clamp slit and reaming-depth step are referenced to
            # the top face. BB fishmouths and other mounting holes stay fixed.
            s=v@seat_axis
            length=base[keys["seat"]]
            depth=base.get("seat_ream_depth")
            moves=s>=length-36.1
            if depth is not None:
                moves |= np.abs(s-(length-depth))<.03
            add("seat",moves[:,None]*seat_axis)
