"""Inventory fixed project binaries for a private R2 import. This tool only reads the source."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sqlite3
import tarfile
from tempfile import NamedTemporaryFile
from uuid import UUID
from apps.api.terrain_library import BASE_ARTIFACTS, OPTIONAL_ARTIFACTS

SCENE_REVISIONS = 'select r.revision from scene_revisions r join scenes s on s.id=r.scene_id where s.project_code=?'


def inventory(library: Path, connection: str, project: str):
    library = library.resolve(strict=True)
    database = library / 'library.sqlite3'
    if database.is_symlink():
        raise ValueError('Unexpected library symlink')
    files = {}

    def add(kind, relative, expected, size=None):
        path = library / relative
        if not re.fullmatch('[a-f0-9]{64}', expected) or path.resolve(strict=True) != path or not path.is_file():
            raise ValueError(f'Invalid catalogued file: {relative}')
        if relative in files:
            if files[relative]['sha256'] != expected or (size is not None and files[relative]['bytes'] != size):
                raise ValueError(f'Conflicting references: {relative}')
            return
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            length = os.fstat(stream.fileno()).st_size
        if digest != expected or (size is not None and length != size):
            raise ValueError(f'File differs from its fixed revision: {relative}')
        files[relative] = {'kind': kind, 'path': relative, 'sha256': digest, 'bytes': length}

    def identifier(value):
        if str(UUID(value)) != value:
            raise ValueError('Invalid fixed version identifier')
        return value

    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('pragma query_only=on')
        db.execute('begin')
        scopes = db.execute('select ontobase_connection_id,project_code from workspace_scope').fetchall()
        if [tuple(row) for row in scopes] != [(connection, project)]:
            raise ValueError('Source library does not match the requested project and connection')

        def fetch_one(query, key):
            row = db.execute(query, (key,)).fetchone()
            if row is None:
                raise ValueError(f'Fixed source missing: {key}')
            return row

        models = db.execute(f'''select model_version_id from scene_resource_uses where revision in ({SCENE_REVISIONS})
            union select v.version_id from project_model_versions v join project_model_assets a on a.id=v.asset_id
            where a.project_code=?''', (project, project)).fetchall()
        for (key,) in models:
            version = identifier(key)
            model = fetch_one('select sha256,bytes from versions where id=?', version)
            add('model', f'files/{version}.glb', model['sha256'], model['bytes'])
            thumbnail = db.execute("select image_sha256,bytes from model_thumbnails where source_sha256=? and state='ready'",
                                   (model['sha256'],)).fetchone()
            if thumbnail:
                add('thumbnail', f"thumbnails/files/{model['sha256']}.png", thumbnail['image_sha256'], thumbnail['bytes'])

        terrains = db.execute(f'select distinct terrain_version_id from scene_terrain_uses where revision in ({SCENE_REVISIONS})', (project,))
        for (key,) in terrains:
            prefix = f'terrains/versions/{identifier(key)}'
            row = fetch_one('select sha256,report_sha256,manifest from terrain_versions where id=?', key)
            add('terrain', prefix + '/source.tif', row['sha256'])
            add('terrain', prefix + '/derived/report.json', row['report_sha256'])
            artifacts = json.loads(row['manifest'])
            names = {item['artifactId'] for item in artifacts}
            required = BASE_ARTIFACTS | {'source.tif'}
            if len(names) != len(artifacts) or not required <= names <= required | OPTIONAL_ARTIFACTS:
                raise ValueError('Unknown terrain artifact set')
            for artifact in artifacts:
                folder = prefix + ('/' if artifact['artifactId'] == 'source.tif' else '/derived/')
                add('terrain', folder + artifact['artifactId'], artifact['sha256'], artifact['bytes'])

        images = db.execute(f'select distinct imagery_version_id from scene_imagery_uses where revision in ({SCENE_REVISIONS})', (project,))
        for (key,) in images:
            prefix = f'imagery/versions/{identifier(key)}'
            row = fetch_one('select sha256,manifest from imagery_versions where id=?', key)
            texture = json.loads(row['manifest'])
            add('imagery', prefix + '/source.tif', row['sha256'])
            add('imagery', prefix + '/texture.png', texture['sha256'], texture['bytes'])

    rows = [files[name] for name in sorted(files)]
    return {'connection': connection, 'project': project, 'kinds': dict(Counter(row['kind'] for row in rows)),
            'bytes': sum(row['bytes'] for row in rows), 'files': rows}


def export_archive(library: Path, manifest: dict, destination: Path):
    library = library.resolve(strict=True)
    if destination.exists() or destination.is_symlink() or destination.parent.resolve().is_relative_to(library):
        raise ValueError('Choose a new archive outside the project library.')
    rows = manifest['files']
    with NamedTemporaryFile(dir=destination.parent) as temporary:
        with tarfile.open(fileobj=temporary, mode='w') as archive:
            data = json.dumps(manifest, indent=2).encode() + b'\n'
            entry = tarfile.TarInfo('manifest.json')
            entry.size = len(data)
            archive.addfile(entry, BytesIO(data))
            for row in rows:
                path = library / row['path']
                if Path(row['path']).is_absolute() or not path.is_relative_to(library) or path.resolve(strict=True) != path or not path.is_file():
                    raise ValueError('Invalid project file in archive')
                entry = tarfile.TarInfo(row['path'])
                entry.size = row['bytes']
                with path.open('rb') as source:
                    if os.fstat(source.fileno()).st_size != entry.size:
                        raise ValueError('Source size changed during export')
                    archive.addfile(entry, source)
        temporary.seek(0)
        with tarfile.open(fileobj=temporary, mode='r:') as checked:
            if checked.getnames() != ['manifest.json', *(row['path'] for row in rows)]:
                raise ValueError('Archive contents differ from the project manifest')
            for row in rows:
                with checked.extractfile(row['path']) as stream:
                    if hashlib.file_digest(stream, 'sha256').hexdigest() != row['sha256']:
                        raise ValueError('Archived file differs from its fixed revision')
        os.link(temporary.name, destination)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--library', type=Path, required=True)
    parser.add_argument('--connection', required=True)
    parser.add_argument('--project', required=True)
    parser.add_argument('--export-tar', type=Path, help='Write a verified private archive to a new path.')
    args = parser.parse_args()
    manifest = inventory(args.library, args.connection, args.project)
    if args.export_tar:
        export_archive(args.library, manifest, args.export_tar)
    print(json.dumps(manifest, indent=2))
