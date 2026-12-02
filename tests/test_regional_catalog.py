"""Regional publication, read filtering and fixed revision boundaries."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import hashlib
import json
import sqlite3
import unittest

from apps.api.authority import PreviewError
from apps.api.regional_catalog import read
from tools.publish_regional_catalog import activate, build, rollback
from tools.wind_catalog import GEM_RELEASE, GEM_SOURCE, GEM_WORKBOOK, SOURCES, write_database


def observation(source, layer, source_id, name, geometry=None, bounds=None):
    return dict(source=source,layer=layer,source_id=source_id,name=name,country='Sample',status='Approved',
                installation='Wind',capacity_mw=None,turbine_count=0,source_updated='',raw={'discard':'private fixture'},
                coordinate_quality={'windfarms':'source_site_point','windfarmspoly':'source_site_boundary',
                                    'wind':'unresolved_source_grid'}[layer],geometry=geometry,bounds=bounds,issues=[])


class RegionalCatalogTests(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)/'active'
        self.folder=Path(folder.name)

    def build(self, label, *, state='complete', rename='Beta offshore', with_gem=False):
        batch=self.folder/label
        batch.mkdir()
        records=[
            observation('emodnet','windfarms','point','Alpha offshore',{'type':'Point','coordinates':[9,56]},[9,56,9,56]),
            observation('emodnet','windfarmspoly','boundary',rename,{'type':'Polygon','coordinates':[[[9,56],[10,56],[9,57],[9,56]]]},[9,56,10,57]),
            observation('repd','wind','uk','Gamma onshore'),
            observation('repd','wind','nameless','')]
        manifest=dict(schema_version=1,state=state,sources=SOURCES,retrieved_at='2026-10-20',observations=len(records),repd_release='fixture')
        if with_gem:
            raw = b'synthetic wind directory source'
            (batch/'raw').mkdir()
            (batch/'raw'/'gwpt.xlsx').write_bytes(raw)
            fixture_hash = hashlib.sha256(raw).hexdigest()
            manifest.update(sources={**SOURCES,'gem':GEM_SOURCE},
                            gem_workbook=dict(release=GEM_RELEASE,url=GEM_WORKBOOK,sha256=fixture_hash))
            for num, accuracy, location in ((1,'source_approximate_point',[118,32]),(2,'source_exact_point',[118.1,32.1])):
                row = observation('gem','windfarms',f'G{num}', 'Harbour Wind',{'type':'Point','coordinates':location})
                row.update(layer='phase',coordinate_quality=accuracy,raw=dict(locationId='L7',phaseName=str(num),
                           localName='示例海湾风场',otherNames='Harbor Wind',coverageClass='Below Threshold' if num==2 else 'Data'))
                records.append(row)
            manifest['observations']=len(records)
        counts=write_database(batch/'catalog.sqlite',records,manifest)
        manifest['counts']=[dict(source=s,layer=l,count=n) for s,l,n in counts]
        (batch/'manifest.json').write_text(json.dumps(manifest))
        target=self.folder/(label+'.sqlite')
        if with_gem:
            with patch('tools.publish_regional_catalog.GEM_SHA256',fixture_hash):
                build(batch,target)
        else:
            build(batch,target)
        return target

    def test_global_phases_aliases_accuracy_and_rollback(self):
        legacy = activate(self.root,self.build('legacy'))
        identity = activate(self.root,self.build('world',with_gem=True))
        first = read(self.root,dict(q='海湾',source='gem',limit=1))
        self.assertEqual((first['total'], first['nextOffset'], first['items'][0]['phaseName']), (2,1,'1'))
        self.assertEqual(first['publication']['sources']['gem'], {
            'metadataUrl':GEM_SOURCE['metadata'], 'licenseUrl':GEM_SOURCE['license'], 'attribution':GEM_SOURCE['attribution']})
        page = read(self.root,dict(q='HARBOR',source='gem',offset=1,limit=1,catalogRevision=identity))
        detail = read(self.root,dict(id=page['items'][0]['id'],catalogRevision=identity))['item']
        self.assertEqual((detail['locationId'],detail['phaseName'],detail['coverageClass']),('L7','2','Below Threshold'))
        self.assertEqual(first['items'][0]['locationAccuracy'],'source_approximate_point')
        self.assertEqual(detail['locationAccuracy'],'source_exact_point')
        self.assertEqual(read(self.root,dict(source='gem',bbox=[117.9,31.9,118.05,32.05]))['total'],1)
        self.assertEqual(detail['geometry'],{'type':'Point','coordinates':[118.1,32.1]})
        batch = self.folder/'world'
        (batch/'raw'/'gwpt.xlsx').write_bytes(b'changed file')
        with self.assertRaisesRegex(ValueError,'GEM workbook'):
            build(batch,self.folder/'bad.sqlite')
        self.assertEqual(read(self.root,{})['catalogRevision'],identity)
        rollback(self.root,legacy)
        self.assertNotIn('gem',read(self.root,{})['publication']['sources'])
        self.assertEqual(read(self.root,dict(source='gem'))['total'],0)

    def test_query_projects_only_public_fields_and_checks_revision(self):
        identity=activate(self.root,self.build('first'))
        first=read(self.root,dict(q='OFFSHORE',limit=1))
        self.assertEqual((first['total'],first['nextOffset'],first['catalogRevision']),(2,1,identity))
        self.assertEqual(first['items'][0]['longitude'],9)
        self.assertNotIn('raw',first['items'][0])
        second=read(self.root,dict(q='offshore',offset=1,limit=1,catalogRevision=identity))
        detail=read(self.root,dict(id=second['items'][0]['id'],catalogRevision=identity))['item']
        self.assertEqual((detail['locationAccuracy'],detail['geometry']['type'],detail['longitude']),
                         ('source_site_boundary','Polygon',None))
        uk,=read(self.root,dict(source='repd'))['items']
        self.assertEqual((uk['locationAccuracy'],uk['longitude'],uk['turbineCount']),('unresolved_source_grid',None,0))
        self.assertEqual(read(self.root,dict(bbox=[8,55,11,58]))['total'],2)
        with self.assertRaises(PreviewError) as raised:
            read(self.root,dict(offset=1))
        self.assertEqual(raised.exception.status,422)

    def test_bad_batch_preserves_current_and_activation_and_rollback_are_pinned(self):
        first=activate(self.root,self.build('first'))
        with self.assertRaises(ValueError):
            self.build('bad',state='failed')
        self.assertEqual(read(self.root,{})['catalogRevision'],first)
        next_revision=activate(self.root,self.build('second',rename='New name'))
        self.assertNotEqual(first,next_revision)
        with self.assertRaises(PreviewError) as raised:
            read(self.root,dict(offset=1,catalogRevision=first))
        self.assertEqual((raised.exception.status,raised.exception.code),(409,'CATALOG_CHANGED'))
        rollback(self.root,first)
        self.assertEqual(read(self.root,dict(q='beta'))['total'],1)

    def test_repd_point_requires_verified_grid_and_raw_checksums_before_publication(self):
        previous = activate(self.root, self.build('first'))
        batch = self.folder / 'first'
        target = self.folder / 'replacement.sqlite'
        with sqlite3.connect(batch / 'catalog.sqlite') as db:
            db.execute("update observation set coordinate_quality='source_site_point', country='England', "
                       "geometry_json=? where source_id='uk'", (json.dumps({'type':'Point','coordinates':[0,52]}),))
        with self.assertRaisesRegex(ValueError, 'no verified source grid'):
            build(batch, target)
        manifest_file = batch / 'manifest.json'
        manifest = json.loads(manifest_file.read_text())
        manifest['repd_grid'] = dict(verified=True, sourceCrs='EPSG:27700', targetCrs='OGC:CRS84',
                                     definitionsSha256='0'*64, gridSha256='0'*64)
        manifest_file.write_text(json.dumps(manifest))
        (batch / 'raw').mkdir()
        (batch / 'raw' / 'repd.xlsx').write_bytes(b'different source')
        with self.assertRaisesRegex(ValueError, 'does not match'):
            build(batch, target)
        self.assertFalse(target.exists())
        self.assertEqual(read(self.root, {})['catalogRevision'], previous)
