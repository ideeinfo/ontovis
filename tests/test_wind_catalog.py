import importlib.util
import io
import json
from types import SimpleNamespace
from pathlib import Path
import sqlite3
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('catalog', Path(__file__).parents[1]/'tools/wind_catalog.py')
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)

class CatalogTests(unittest.TestCase):
    def gem_book(self, *, second_id='G11', longitude=103, accuracy='approximate', title=None):
        try:
            from openpyxl import Workbook
        except ImportError:
            self.skipTest('Install tools/requirements-catalog.txt for the workbook parser tests')
        book = Workbook()
        book.active.title = 'About'
        book.active.append([title or c.GEM_RELEASE])
        book.active.append(['Distributed under a Creative Commons Attribution 4.0 International License.'])
        book.active.append(['Source citation'])
        columns = ['GEM location ID','GEM phase ID','Project Name','Phase Name','Country/Area',
                   'Project Name in Local Language / Script','Other Name(s)','Longitude','Latitude',
                   'Location accuracy','Status','Installation Type','Capacity (MW)','Date Last Researched']
        for sheet, ident in (('Data','G10'), ('Below Threshold',second_id)):
            ws=book.create_sheet(sheet)
            ws.append(columns)
            ws.append(['L7',ident,'Harbour Wind',2,'Example','示例海湾风场','Harbor Wind',longitude,32,
                       accuracy,'operating','Onshore',8,'2025/06/10'])
        out=io.BytesIO()
        book.save(out)
        book.close()
        return out.getvalue()

    def test_gem_workbook_preserves_both_sheets_and_individual_phases(self):
        a,b=c.gem_records(self.gem_book())
        self.assertEqual((a['source_id'],b['source_id'],a['raw']['locationId'],b['raw']['locationId']),('G10','G11','L7','L7'))
        self.assertEqual((a['raw']['coverageClass'],b['raw']['coverageClass']),('Data','Below Threshold'))
        self.assertEqual((b['raw']['phaseName'],b['raw']['localName'],b['coordinate_quality']),('2','示例海湾风场','source_approximate_point'))
        self.assertEqual(a['geometry'],{'type':'Point','coordinates':[103,32]})
        for kwargs in ({'longitude':None},{'longitude':200},{'accuracy':''}):
            with self.subTest(kwargs=kwargs):
                item=next(c.gem_records(self.gem_book(**kwargs)))
                self.assertIsNone(item['geometry'])
                self.assertEqual(item['coordinate_quality'],'unlocated_source')

    def test_gem_wrong_release_unknown_accuracy_and_duplicate_identity_are_rejected(self):
        for kwargs in ({'second_id':'G10'},{'title':'Different edition'},{'accuracy':'unverified exact'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                list(c.gem_records(self.gem_book(**kwargs)))

    def page(self, ids, matched=3):
        return json.dumps(dict(type='FeatureCollection', numberMatched=matched, numberReturned=len(ids), features=[dict(id=x) for x in ids])).encode()
    def test_pagination(self):
        pages=iter([self.page(['a','b']),self.page(['c'])])
        self.assertEqual(sum(len(x[2]) for x in c.wfs_pages('windfarms',lambda _:next(pages),2)),3)
    def test_duplicate_page_rejected(self):
        pages=iter([self.page(['a','b']),self.page(['a'])])
        with self.assertRaisesRegex(ValueError,'duplicate'):
            list(c.wfs_pages('windfarms',lambda _:next(pages),2))
    def test_changing_count_rejected(self):
        pages=iter([self.page(['a','b']),self.page(['c'],4)])
        with self.assertRaisesRegex(ValueError,'changed'):
            list(c.wfs_pages('windfarms',lambda _:next(pages),2))
    def test_short_page_rejected(self):
        with self.assertRaisesRegex(ValueError,'Incomplete'):
            list(c.wfs_pages('windfarms',lambda _:self.page(['a']),2))
    def test_nonfinite_and_fractional_counts(self):
        issues=[]
        self.assertIsNone(c.numeric('NaN',issues,'capacity'))
        self.assertIsNone(c.numeric('2.4',issues,'turbines',True))
        self.assertEqual(len(issues),2)
    def test_geometry_axis_bounds(self):
        self.assertEqual(c.geometry_bounds(dict(type='Point',coordinates=[2.84,51.69])),[2.84,51.69,2.84,51.69])
        with self.assertRaises(ValueError):
            c.geometry_bounds(dict(type='Point',coordinates=[51,180]))
    def test_repd_grid_not_mistaken_for_wgs84(self):
        raw=b'Ref ID,Site Name,Technology Type,Country,X-coordinate,Y-coordinate,Installed Capacity (MWelec),Development Status,No. of Turbines\n1,Farm,Wind Onshore,England,300000,400000,10,Operational,4\n'
        row=list(c.repd_records(raw))[0]
        self.assertIsNone(row['geometry'])
        self.assertEqual(row['raw']['X-coordinate'],'300000')
        self.assertIn('grid_crs_unverified',row['issues'])
    def test_workbook_must_match_the_csv_release_and_official_host(self):
        host='https://assets.publishing.service.gov.uk'
        csv=host+'/media/a/REPD_Publication_Q3_2026.csv'
        correct=host+'/media/b/REPD_Publication_Q3_2026.xlsx'
        others=[host+'/media/c/REPD_Publication_Q2_2026.xlsx',
                correct.replace(host,'https://other.example'),correct.replace('https:', 'http:')]
        page=lambda urls: ''.join(f'<a href="{value}">File</a>' for value in urls).encode()
        self.assertIsNone(c.repd_workbook_url(page(others),csv))
        self.assertEqual(c.repd_workbook_url(page(others+[correct,correct]),csv),correct)
        self.assertIsNone(c.repd_workbook_url(page([correct,correct.replace('/b/', '/d/')]),csv))
    @unittest.skipUnless(importlib.util.find_spec('openpyxl'), 'install the optional catalog dependencies')
    def test_definition_sheet_names_both_axes_and_the_grid(self):
        from openpyxl import Workbook
        def workbook(x,y=None,conflicting=False):
            book=Workbook()
            sheet=book.active
            sheet.title='Definition Sheet'
            sheet.append([None,None,None,'X-coordinate',x])
            sheet.append([None,None,None,'Y-coordinate',y])
            if conflicting:
                sheet.append([None,None,None,'X-coordinate','Unknown coordinate system'])
                sheet.append([None,None,None,'X-coordinate',x])
            stream=io.BytesIO()
            book.save(stream)
            book.close()
            return stream.getvalue()
        description='X & Y coordinates for development site in British National Grid'
        self.assertTrue(c.repd_defines_british_grid(workbook(description)))
        self.assertFalse(c.repd_defines_british_grid(workbook('uncertain grid')))
        self.assertFalse(c.repd_defines_british_grid(workbook(description,'WGS84 latitude')))
        self.assertFalse(c.repd_defines_british_grid(workbook(description,conflicting=True)))
    def test_grid_coverage_missing_and_invalid_values(self):
        calls=[]
        def transform(x,y):
            calls.append((x,y))
            return 1.716075276,52.658006153
        projection=SimpleNamespace(transform=transform,area_of_use=SimpleNamespace(west=-9,south=49.75,east=2.01,north=61.01))
        row={'Country':'England','X-coordinate':'651409.903','Y-coordinate':'\t313177.270'}
        issues=[]
        self.assertEqual(c.repd_point(row,projection,issues),{'type':'Point','coordinates':[1.716075,52.658006]})
        self.assertEqual(calls,[(651409.903,313177.27)])
        for extra,reason in [({'Country':'Northern Ireland'},'outside_verified_grid_area'),
                             ({'X-coordinate':'NaN'},'invalid_source_grid'),
                             ({'Y-coordinate':''},'invalid_source_grid'),
                             ({'X-coordinate':'-4','Y-coordinate':'52'},'invalid_source_grid')]:
            issues=[]
            self.assertIsNone(c.repd_point(row|extra,projection,issues))
            self.assertEqual(issues,[reason])
        for lon,lat in [(float('inf'),float('inf')),(32,52)]:
            projection.transform=lambda x,y:(lon,lat)
            issues=[]
            self.assertIsNone(c.repd_point(row,projection,issues))
            self.assertEqual(issues,['outside_verified_grid_area'])
    def test_repd_equal_duplicates_are_recorded_and_conflicts_are_rejected(self):
        header=b'Ref ID,Site Name,Technology Type,Country,X-coordinate,Y-coordinate,Installed Capacity (MWelec),Development Status,No. of Turbines\n'
        row=b'1,Farm,Wind Onshore,England,300000,400000,10,Operational,4\n'
        duplicates=[]
        self.assertEqual(len(list(c.repd_records(header+row+row,identical_duplicates=duplicates))),1)
        self.assertEqual(duplicates,['1'])
        with self.assertRaisesRegex(ValueError,'Conflicting duplicate'):
            list(c.repd_records(header+row+row.replace(b'Operational',b'Planning')))
    def test_discovery_rejects_ambiguous_or_untrusted(self):
        with self.assertRaises(ValueError):
            c.discover_repd(b'<a href="https://example.com/REPD.csv">Download</a>')
    def test_failed_batch_cannot_look_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'batch'
            def fail(_): raise ValueError('offline')
            with self.assertRaises(ValueError): c.collect(p,fail)
            self.assertEqual(json.loads((p/'manifest.json').read_text())['state'],'failed')
            self.assertFalse((p/'catalog.sqlite').exists())
            with self.assertRaises(FileExistsError): c.collect(p,fail)
    def test_missing_source_name_is_quarantined(self):
        r=c.emodnet_record('windfarms',dict(id='windfarms.9',properties={},geometry=None))
        self.assertIn('missing_name',r['issues'])
        self.assertEqual(r['name'],'')
    def test_source_scoped_ids_remain_separate(self):
        feature=dict(id='windfarms.1',properties=dict(name='Example',country='France',power_mw=10,n_turbines=2),geometry=dict(type='Point',coordinates=[-2,47]))
        r=c.emodnet_record('windfarms',feature)
        r2=dict(r,layer='windfarmspoly',coordinate_quality='source_site_boundary')
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'catalog.sqlite'
            c.write_database(p,[r,r2],dict(retrieved_at='2026-10-20'))
            with sqlite3.connect(p) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM observation').fetchone()[0],2)
                self.assertEqual(db.execute('SELECT count(*) FROM catalog_points').fetchone()[0],1)

if __name__=='__main__':unittest.main()
