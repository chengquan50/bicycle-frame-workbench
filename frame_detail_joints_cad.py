"""Construct and remeasure plates registered against two original projected views."""
import FreeCAD as App
import Part


def _folded_section(plate,face,normal):
    bends=plate['edge_bends'];span=plate['span_mm']+4
    def coords(points):return [App.Vector(x,-span/2,z) for x,z in points]
    sections=[]
    for bend in bends:
        outer,inner=coords(bend['outer']),coords(bend['inner'])
        sections.append([Part.Arc(*outer[:3]).toShape(),Part.makeLine(outer[2],outer[3]),
                         Part.makeLine(outer[3],inner[3]),Part.makeLine(inner[3],inner[2]),Part.Arc(*inner[2::-1]).toShape()])
    a,b=bends
    edges=[*sections[0],Part.makeLine(coords(a['inner'])[0],coords(b['inner'])[0]),
           *(edge.reversed() for edge in reversed(sections[1])),Part.makeLine(coords(b['outer'])[0],coords(a['outer'])[0])]
    formed=Part.Face(Part.Wire(edges)).extrude(App.Vector(0,span,0))
    margin=max(b['straight_mm']+b['outer_radius_mm']+plate['thickness_mm'] for b in bends)+1
    mask=face.copy();mask.translate(-normal*margin)
    return formed.common(mask.extrude(normal*margin*2))


def _add_rib(shape,rib,plate,face,normal):
    sign= rib['side'];r=rib['radius_mm'];h=rib['rise_mm'];gauge=plate['thickness_mm']
    p,q=[App.Vector(*k)+normal*sign*(gauge/2+h-r) for k in rib['ends_xyz']]
    direction=(q-p)/(q-p).Length
    radial=normal-direction*direction.dot(normal);radial=radial/radial.Length
    start,end=p-direction*r,q+direction*r
    meridian=[Part.Arc(start,p+(radial-direction)*(r/2**.5),p+radial*r).toShape(),
              Part.makeLine(p+radial*r,q+radial*r),
              Part.Arc(q+radial*r,q+(radial+direction)*(r/2**.5),end).toShape(),Part.makeLine(end,start)]
    roof=Part.Face(Part.Wire(meridian)).revolve(p,direction,360)
    # Clip to the observed outside face. Preserve the inside sheet surface where no
    # corresponding depression was drawn. A small boolean overlap prevents coplanar seams.
    clip=face.copy();clip.translate(normal*(gauge/2+sign*(gauge/2-.05)))
    return shape.fuse(roof.common(clip.extrude(normal*sign*(h+.1)))).removeSplitter()


def build_plate(plate,supports,seat,notes):
    vec=App.Vector
    nx,nz=plate['normal_xz'];normal=vec(nx,0,nz)
    gauge=plate['thickness_mm'];offset=normal*(-gauge/2)
    source=plate['outline_edges']
    center=vec(plate['center_xz'][0],0,plate['center_xz'][1])
    def point(p):
        original=vec(*p)
        return original-normal*(original-center).dot(normal)+offset
    endpoints=[(point(edge['start'])+point(source[i-1]['end']))*.5 for i,edge in enumerate(source)]
    edges=[]
    for i,edge in enumerate(source):
        a,b=endpoints[i],endpoints[(i+1)%len(source)]
        edges.append(Part.Arc(a,point(edge['mid']),b).toShape() if 'mid' in edge else Part.makeLine(a,b))
    face=Part.Face(Part.Wire(edges))
    shape=_folded_section(plate,face,normal) if plate.get('edge_bends') else face.extrude(normal*gauge)
    for index,rib in enumerate(plate.get('press_ribs',[]),1):
        try:
            shape=_add_rib(shape,rib,plate,face,normal)
            if shape.isNull():raise ValueError('The formed sheet is empty.')
        except (Part.OCCError,RuntimeError,ValueError) as exc:
            raise ValueError(f"压筋 {index} 与图示板面无法形成有效实体 ({exc})") from exc
    for hole in plate['holes']:
        origin=vec(*hole['center_xyz'])+offset-normal
        shape=shape.cut(Part.makeCylinder(hole['diameter_mm']/2,gauge+2,origin,normal))
    receivers=[b[4] for b in supports]
    if plate.get('notch_diameter_mm'):receivers.append(seat)
    for receiver in receivers:
        if shape.BoundBox.intersect(receiver.BoundBox):shape=shape.cut(receiver)
    if len(shape.Solids)!=1 or not shape.isValid():raise ValueError('连接板与选定支撑管的配合产生断裂，请核对原图两视图配准。')
    notes.extend(plate.get('assumptions',[]));return shape.Solids[0]


def measure_plate(shape,plate,index,expected,values):
    nx,nz=plate['normal_xz'];normal=App.Vector(nx,0,nz)
    faces=[f.Surface for f in shape.Faces]
    skins=sorted(((f.Area,f.Surface.Position.dot(normal)) for f in shape.Faces if f.Surface.TypeId=='Part::GeomPlane' and abs(f.Surface.Axis.dot(normal))>.9999),reverse=True)
    if len(skins)<2:raise ValueError('回读连接板后缺少一对板面。')
    first=skins[0][1];other=next((pos for _,pos in skins if abs(pos-first)>.1),None)
    if other is None:raise ValueError('连接板的相对板面均未检出。')
    field=f'bridge_{index}_thickness';expected[field]=plate['thickness_mm'];values[field]=abs(other-first)
    notch_center=plate.get('notch_datum',{}).get('center_xyz')
    if notch_center:
        axis_point=App.Vector(*notch_center)
        cuts=[s.Radius for s in faces if s.TypeId=='Part::GeomCylinder' and abs(s.Axis.dot(normal))>.999999
              and (s.Center-axis_point).cross(normal).Length<.03]
        if not cuts:raise ValueError(f"{plate['name']} 的 STEP 中没有位于图示弧心及板法线的圆弧缺口。")
        field=f'bridge_{index}_seat_notch_diameter';expected[field]=plate['notch_diameter_mm'];values[field]=2*max(cuts)
    for i,hole in enumerate(plate['holes'],1):
        axis_point=App.Vector(*hole['center_xyz'])
        cylinders=[s for s in faces if s.TypeId=='Part::GeomCylinder' and abs(s.Axis.dot(normal))>.999999
                   and (s.Center-axis_point).cross(normal).Length<.1]
        if not cylinders:raise ValueError('回读连接板后中心孔不在图示轴位。')
        field=f'bridge_{index}_hole_{i}';expected[field]=hole['diameter_mm'];values[field]=2*max(s.Radius for s in cylinders)
    for i,rib in enumerate(plate.get('press_ribs',[]),1):
        sign=rib['side'];r=rib['radius_mm'];h=rib['rise_mm'];base=App.Vector(*rib['ends_xyz'][0])+normal*(sign*plate['thickness_mm']/2)
        target=base+normal*(sign*(h-r));y=App.Vector(0,1,0)
        crowns=[s for s in faces if s.TypeId=='Part::GeomCylinder' and abs(s.Axis.dot(y))>.9999 and (s.Center-target).cross(y).Length<.12]
        if not crowns:raise ValueError('STEP 中未找到位于图示站位的板面冲压筋。')
        c=crowns[0];field=f'bridge_{index}_rib_{i}_rise';expected[field]=h;values[field]=sign*(c.Center-base).dot(normal)+c.Radius
    for i,bend in enumerate(plate.get('edge_bends',[]),1):
        # Match both tangent-edge fillets by their common cylinder axis at this end.
        a,m,b,_=bend['outer'];edge=Part.Arc(*[App.Vector(x,0,z) for x,z in (a,m,b)]).toShape();center=edge.Curve.Center
        radii=sorted(s.Radius for s in faces if s.TypeId=='Part::GeomCylinder' and abs(s.Axis.y)>.9999 and
                     (s.Center-center).cross(App.Vector(0,1,0)).Length<.1)
        if len(radii)<2:raise ValueError('STEP 中未找到连接板折边的内、外圆角。')
        for label,actual in (('inner',radii[0]),('outer',radii[-1])):
            field=f'bridge_{index}_bend_{i}_{label}_radius';expected[field]=bend[label+'_radius_mm'];values[field]=actual
