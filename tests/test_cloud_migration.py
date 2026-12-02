import hashlib
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest
from uuid import uuid4

from tools.build_workbench import stage_media
from tools.cloud_project_assets import export_archive, inventory
from tools.prepare_cloudflare_release import prepare


class ProductionPackageTests(unittest.TestCase):
    def test_only_production_build_and_public_files_are_packaged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media, dist, result = root / 'media', root / 'dist', root / 'package'
            media.mkdir()
            (media / 'login-background.mp4').write_bytes(b'\x00\x00\x00\x18ftypmp42')
            (media / 'login-background-poster.webp').write_bytes(b'RIFF0000WEBPtest')
            manifest = stage_media(media, dist)
            (dist / 'assets').mkdir()
            entry = dist / 'assets/index-12345678.js'
            scripts = 'https://demo.ontobase.ai ' + ' '.join(value['url'] for value in manifest.values())
            entry.write_text(scripts)
            (dist / 'index.html').write_text('<script src="/assets/index-12345678.js"></script>')
            (dist / 'model-thumbnail-renderer.js').write_text('renderer')
            backup = dist / 'library.sqlite3'
            backup.write_bytes(b'private')
            with self.assertRaisesRegex(ValueError, 'Unexpected build entry'):
                prepare(dist, result, 'a' * 40)
            backup.unlink()
            for test_domain in ('vis-media.ontobase.ai', 'test.ontobase.ai', 'testvis.ontobase.ai'):
                entry.write_text(scripts + ' ' + test_domain)
                with self.assertRaisesRegex(ValueError, 'production OntoBase'):
                    prepare(dist, result, 'a' * 40)
            entry.write_text(scripts)
            self.assertEqual(prepare(dist, result, 'a' * 40), 6)
            cfg = json.loads((result / 'wrangler.json').read_text())
            self.assertEqual(cfg['routes'], [])
            self.assertFalse(cfg['workers_dev'] or cfg['preview_urls'])
            self.assertEqual(cfg['vars']['ONTOVIS_FRONTEND_RELEASE'], 'a' * 40)
            digest = json.loads((result / 'package-sha256.json').read_text())['publicFiles']
            self.assertEqual(digest['assets/' + entry.name], hashlib.sha256(entry.read_bytes()).hexdigest())


class AssetInventoryTests(unittest.TestCase):
    def test_archive_is_private_verified_and_never_replaces_an_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp) / 'library'
            library.mkdir()
            (library / 'fixed').write_bytes(b'abc')
            (library / 'unrelated').write_bytes(b'other')
            archive = Path(tmp) / 'export.tar'
            manifest = {'files': [{'path': 'fixed', 'sha256': hashlib.sha256(b'abc').hexdigest(), 'bytes': 3}]}
            export_archive(library, manifest, archive)
            self.assertEqual(archive.stat().st_mode & 0o777, 0o600)
            with tarfile.open(archive) as packed:
                self.assertEqual(packed.getnames(), ['manifest.json', 'fixed'])
                self.assertEqual(json.load(packed.extractfile('manifest.json')), manifest)
                self.assertEqual(packed.extractfile('fixed').read(), b'abc')
            for target in (archive, library / 'nested.tar'):
                with self.assertRaisesRegex(ValueError, 'new archive'):
                    export_archive(library, manifest, target)
            (library / 'fixed').write_bytes(b'xyz')
            partial = Path(tmp) / 'partial.tar'
            with self.assertRaisesRegex(ValueError, 'differs from its fixed revision'):
                export_archive(library, manifest, partial)
            self.assertFalse(partial.exists())

    def test_scope_digest_and_saved_references_control_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'files').mkdir()
            with closing(sqlite3.connect(root / 'library.sqlite3')) as db, db:
                db.executescript("""
                    create table workspace_scope(ontobase_connection_id,project_code);
                    insert into workspace_scope values('source','P');
                    create table scenes(id,project_code);
                    create table scene_revisions(revision,scene_id);
                    create table scene_resource_uses(revision,model_version_id);
                    create table scene_terrain_uses(revision,terrain_version_id);
                    create table scene_imagery_uses(revision,imagery_version_id);
                    create table project_model_assets(id,project_code);
                    create table project_model_versions(asset_id,version_id);
                    create table versions(id,sha256,bytes);
                    create table model_thumbnails(source_sha256,image_sha256,bytes,state);
                """)
                versions = {}
                for idx, project in enumerate(('P', 'other')):
                    version = versions[project] = str(uuid4())
                    data = project.encode()
                    (root / 'files' / (version + '.glb')).write_bytes(data)
                    db.execute('insert into versions values(?,?,?)', (version, hashlib.sha256(data).hexdigest(), len(data)))
                    db.execute('insert into scenes values(?,?)', (idx, project))
                    db.execute('insert into scene_revisions values(?,?)', (idx, idx))
                    db.execute('insert into scene_resource_uses values(?,?)', (idx, version))
            result = inventory(root, 'source', 'P')
            filename = f"files/{versions['P']}.glb"
            self.assertEqual([row['path'] for row in result['files']], [filename])
            with self.assertRaisesRegex(ValueError, 'does not match'):
                inventory(root, 'source', 'other')
            (root / filename).write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'differs from its fixed revision'):
                inventory(root, 'source', 'P')
