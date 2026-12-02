"""Package a clean production frontend and its Worker without uploading or binding a domain."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile

from tools.build_workbench import FILES, verify_media_build

EDGE = Path(__file__).resolve().parents[1] / 'deploy/cloudflare'
STATIC = re.compile(r'assets/[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8}\.(?:js|css|png|webp|jpe?g|svg|woff2?)')
MEDIA = re.compile(r'media/login-background(?:-poster)?-[a-f0-9]{16}\.(?:mp4|webp)')
ROOT_FILES = {'index.html', 'login-media-manifest.json', 'model-thumbnail-renderer.js'}


def prepare(dist: Path, destination: Path, revision: str):
    if not re.fullmatch(r'[a-f0-9]{40}', revision) or destination.exists():
        raise ValueError('Provide a full Git commit and a new destination directory.')
    files = {}
    for path in dist.rglob('*'):
        name = path.relative_to(dist).as_posix()
        if path.is_symlink():
            raise ValueError(f'Unexpected symbolic link: {name}')
        if path.is_dir() and name in ('assets', 'media'):
            continue
        if not path.is_file() or not (name in ROOT_FILES or STATIC.fullmatch(name) or MEDIA.fullmatch(name)):
            raise ValueError(f'Unexpected build entry: {name}')
        files[name] = path
    if not ROOT_FILES.issubset(files):
        raise ValueError('The product frontend build is incomplete.')
    media = json.loads(files['login-media-manifest.json'].read_text())
    if set(media) != set(FILES) or any(not MEDIA.fullmatch(item['url'].removeprefix('/')) for item in media.values()):
        raise ValueError('Invalid production login media manifest.')
    verify_media_build(dist, media)
    scripts = '\n'.join(path.read_text() for name, path in files.items() if name.startswith('assets/') and path.suffix == '.js')
    if ('https://demo.ontobase.ai' not in scripts or any(name in scripts for name in
            ('test.ontobase.ai', 'testvis.ontobase.ai', 'vis-media.ontobase.ai'))):
        raise ValueError('Build with the production OntoBase origin and same-origin photos.')
    entry = re.search(r'<script\b[^>]*\bsrc="(/assets/[^"]+\.js)"', files['index.html'].read_text())
    if not entry or entry[1][1:] not in files:
        raise ValueError('The frontend entry script is missing.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        package = Path(tmp) / 'package'
        public = package / 'public'
        public.mkdir(parents=True)
        hashes = {}
        for name, path in sorted(files.items()):
            target = public / name
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(path, target)
            hashes[name] = hashlib.sha256(target.read_bytes()).hexdigest()
        config = json.loads((EDGE / 'wrangler.json').read_text())
        config['vars'] = {'ONTOVIS_FRONTEND_RELEASE': revision}
        (package / 'wrangler.json').write_text(json.dumps(config, indent=2) + '\n')
        shutil.copyfile(EDGE / 'worker.mjs', package / 'worker.mjs')
        (package / 'package-sha256.json').write_text(json.dumps(
            {'release': revision, 'entry': entry[1], 'publicFiles': hashes}, indent=2) + '\n')
        package.rename(destination)
    return len(files)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dist', required=True, type=Path)
    parser.add_argument('--destination', required=True, type=Path)
    parser.add_argument('--revision', required=True)
    args = parser.parse_args()
    print(f'Packaged {prepare(args.dist, args.destination, args.revision)} public files.')
