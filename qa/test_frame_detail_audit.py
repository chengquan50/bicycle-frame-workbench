"""A STEP can pass its own parameter checks while a second source-only sleeve is absent."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'desktop'/'ezdxf-1.4.4.zip'))

from frame_detail_audit import _execute


@unittest.skipUnless(importlib.util.find_spec('FreeCAD'),'Requires FreeCAD STEP geometry')
class SourceVersusSolid(unittest.TestCase):
    def test_view_cropping_keeps_a_located_block_and_isolates_other_views(self):
        import ezdxf
        import FreeCAD as App
        import Part
        from frame_detail_audit import _raw_checks, _cylinders

        with tempfile.TemporaryDirectory() as scratch:
            drawing=ezdxf.new()
            block=drawing.blocks.new('BRACKET')
            corners=[(-.5,-5),(19.5,-5),(19.5,5),(-.5,5)]
            for a,b in zip(corners,corners[1:]+corners[:1]):
                block.add_line(a,b)
            datum=block.add_circle((9.5,0),2).dxf.handle
            placed=[drawing.modelspace().add_blockref('BRACKET',xy).dxf.handle
                    for xy in ((0,0),(0,18),(-19,0))]
            source=Path(scratch)/'anonymous.dxf'
            drawing.saveas(source)
            doc=App.newDocument('WindowCheck')
            try:
                shape=doc.addObject('Part::Feature','Blank')
                shape.Shape=Part.makeBox(20,3,10,App.Vector(-.5,-1.5,-5))
                doc.recompute()
                side={'origin_drawing_xy':[0.,0.],'x_sign':1,'drawing_unit_to_mm':1,
                      'landmarks':{'axle':[9.5,0.],'other':[36.,0.]},
                      'members':[{'path':[[1,0],[36,0]],'height_mm':4.}],
                      'evidence':{'landmark_refs':{'axle':{'handle':datum,'point':'center','occurrence':0}}}}
                def audit(bounds):
                    return {r['id']:r for r in _raw_checks(source,side,[shape],_cylinders([shape]),bounds)}
                uid='outline-'+placed[0]
                original=audit([-2,-30,40,30])[uid]
                clipped=audit([0,-30,40,30])
                self.assertEqual(set(clipped),{uid})
                located=clipped[uid]
                self.assertEqual(located['view_clip']['registration'],'source_landmark')
                self.assertEqual(located['view_clip']['outside_span_xz_mm'],[.5,0.])
                for key in ('status','matched_edge_fraction','distance_p90_mm'):
                    self.assertEqual(located[key],original[key])
                # The same definition at another placement cannot authorize a full comparison.
                side['evidence']['landmark_refs']['axle']['occurrence']=1
                unlocated=audit([0,-30,40,30])[uid]
                self.assertEqual((unlocated['status'],unlocated['scope']),('unresolved','view_clipped'))
                self.assertNotIn('distance_p90_mm',unlocated)
                self.assertNotIn(uid,audit([10,-30,40,30]))
            finally:
                App.closeDocument(doc.Name)

    def test_installed_side_detects_a_mirrored_sleeve_with_identical_side_projection(self):
        import FreeCAD as App, Part, Import
        from frame_detail_audit import _cylinders,_rider_reference,_handed_guide
        vec=App.Vector
        side={'landmarks':{'rear_axle':[0.,0.],'head_bottom':[100.,90.],'head_top':[100.,120.]},
              'dimensions':{'head_od':20.},'members':[{'role':'seatstay','name':'Pair'}]}
        item={'kind':'cable_guide','member_role':'seatstay','host_side':'R','side_center_xz':[50,20.5],
              'axis_xz':[1,0],'od_mm':9.,'length_mm':12.,'handles':['ABC']}
        with tempfile.TemporaryDirectory() as scratch:
            for y,expectation in ((18.,'mismatch'),(-12.,'matched')):
                doc=App.newDocument('HandFixture'); f=Path(scratch)/f'{y}.step'
                try:
                    def add(label,shape):
                        o=doc.addObject('Part::Feature','Component'); o.Label=label; o.Shape=shape
                    add('Wheel A',Part.makeBox(20,3,20,vec(-10,-60,-10)))
                    add('Wheel B',Part.makeBox(20,3,20,vec(-10,63,-10)))
                    add('Front datum',Part.makeCylinder(10,30,vec(100,3,90)))
                    # Deliberately label the two solids opposite to their physical rider sides.
                    for label,yy in [('01 Pair R',18.),('01 Pair L',-12.)]:
                        add(label,Part.makeCylinder(6,100,vec(0,yy,10),vec(1,0,0)))
                    pos=vec(44,y,20.5); orient=vec(1,0,0)
                    add('Fitting',Part.makeCylinder(4.5,12,pos,orient).cut(Part.makeCylinder(3.9,12,pos,orient)))
                    doc.recompute(); Import.export(doc.Objects,str(f))
                finally: App.closeDocument(doc.Name)
                doc=App.newDocument('IndependentRead')
                try:
                    Import.insert(str(f),doc.Name); objects=[o for o in doc.Objects if o.TypeId=='Part::Feature']
                    cyls=_cylinders(objects); basis=_rider_reference(side,objects,cyls)
                    self.assertEqual((basis['rider_right_y'],basis['wheel_midplane_y_mm']),(-1,3.))
                    check=_handed_guide('optional',item,objects,cyls,side,{'ABC':'焊右上叉'},basis)
                    self.assertEqual(check['status'],expectation)
                    self.assertEqual(check['contacts_by_rider_side']['R']['component'],'01 Pair L')
                    self.assertEqual(check['signed_center_y_from_wheel_mm'],y-3.)
                    opposite=_handed_guide('optional',item,objects,cyls,side,{'ABC':'焊左上叉'},basis)
                    self.assertNotEqual(opposite['status'],expectation)
                    unknown=_handed_guide('optional',item,objects,cyls,side,{'ABC':'L  R'},basis)
                    self.assertEqual(unknown['status'],'unresolved')
                finally: App.closeDocument(doc.Name)

    def test_unselected_source_symbol_and_false_bore(self):
        import ezdxf
        import FreeCAD as App, Part, Import
        with tempfile.TemporaryDirectory() as scratch:
            folder=Path(scratch); dxf=folder/'drawing.dxf'; drawing=ezdxf.new('R2010')
            block=drawing.blocks.new('LOCAL_SLEEVE'); outside=4.5
            for z in (-outside,-3.2,3.2,outside): block.add_line((-6,z),(6,z))
            for x in (-6,6): block.add_line((x,-outside),(x,outside))
            symbols=[drawing.modelspace().add_blockref('LOCAL_SLEEVE',(x,10)) for x in (30,90)]
            drawing.saveas(dxf); source_sha=hashlib.sha256(dxf.read_bytes()).hexdigest()
            doc=App.newDocument('UntaggedCylinder'); step=folder/'frame.step'
            try:
                obj=doc.addObject('Part::Feature','Solid'); obj.Label='Arbitrary name'
                # The correct outside silhouette alone does not prove a hole has been drilled.
                obj.Shape=Part.makeCylinder(outside,12,App.Vector(24,0,10),App.Vector(1,0,0))
                doc.recompute(); Import.export([obj],str(step))
            finally:
                App.closeDocument(doc.Name)
            side={'origin_drawing_xy':[0,0],'x_sign':1,'drawing_unit_to_mm':1,
                  'landmarks':{'rear_axle':[0,0],'head_top':[140,35]},
                  'members':[{'path':[[0,0],[140,0]],'height_mm':20}]}
            plan={'side':side,'source_sha256':source_sha,'model_decision':{'source_sha256':source_sha,'plan_sha256':'a'*64}}
            info={'preview_step_sha256':hashlib.sha256(step.read_bytes()).hexdigest(),'drawing_plan':plan}
            (folder/'validation.json').write_text(json.dumps(info),encoding='utf-8')
            option={'kind':'cable_guide','axis_xz':[1,0],'side_center_xz':[30,10],
                    'od_mm':9,'id_mm':6.4,'length_mm':12,'handles':[symbols[0].dxf.handle]}
            report=_execute(dxf,folder,source_sha,{'attachment':('fitting',option)})
            by_id={row['id']:row for row in report['checks']}
            self.assertEqual(by_id['symbol-'+symbols[0].dxf.handle]['status'],'matched')
            self.assertEqual(by_id['symbol-'+symbols[1].dxf.handle]['status'],'missing')
            self.assertEqual(by_id['attachment']['status'],'mismatch')
            self.assertIsNone(by_id['attachment']['measured']['bore'])
            # Do not take a feature from a different revision on the same sheet.
            plan['model_decision']['proposal']={'revision':'B'}
            (folder/'validation.json').write_text(json.dumps(info),encoding='utf-8')
            uncertain=_execute(dxf,folder,source_sha,{'attachment':('fitting',option)})
            self.assertEqual({c['status'] for c in uncertain['checks']},{'unresolved'})
            plan['model_decision']['proposal']['view_bounds']=[17,-5,43,20]
            (folder/'validation.json').write_text(json.dumps(info),encoding='utf-8')
            limited=_execute(dxf,folder,source_sha,{'attachment':('fitting',option)})
            self.assertIn('symbol-'+symbols[0].dxf.handle,[c['id'] for c in limited['checks']])
            self.assertNotIn('symbol-'+symbols[1].dxf.handle,[c['id'] for c in limited['checks']])
            self.assertNotIn('attachment',[c['id'] for c in limited['checks']])
            # A source drawn in centimetres must produce the same millimetre sleeve witness.
            plan['model_decision'].pop('proposal'); side['drawing_unit_to_mm']=10.
            for entity in block: entity.scale_uniform(.1)
            for ref in symbols: ref.dxf.insert=ref.dxf.insert*.1
            drawing.saveas(dxf); source_sha=hashlib.sha256(dxf.read_bytes()).hexdigest()
            plan['source_sha256']=plan['model_decision']['source_sha256']=source_sha
            (folder/'validation.json').write_text(json.dumps(info),encoding='utf-8')
            metric=_execute(dxf,folder,source_sha,{'attachment':('fitting',option)})
            cm={row['id']:row for row in metric['checks']}
            self.assertEqual(cm['symbol-'+symbols[0].dxf.handle]['status'],'matched')
            self.assertEqual(cm['symbol-'+symbols[0].dxf.handle]['expected']['length_mm'],12.)
            self.assertEqual(cm['auxiliary-registration']['status'],'unresolved')
            with self.assertRaisesRegex(ValueError,'身份'):
                _execute(dxf,folder,'b'*64,{})
            step.write_bytes(step.read_bytes()+b'\n')
            with self.assertRaisesRegex(ValueError,'已变化'):
                _execute(dxf,folder,source_sha,{})


if __name__=='__main__': unittest.main()
