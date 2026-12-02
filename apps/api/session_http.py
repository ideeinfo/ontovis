"""Same-origin HTTP boundary for ONTOVis in-memory user sessions."""
from __future__ import annotations
from http.cookies import SimpleCookie, CookieError
import base64
from http.server import BaseHTTPRequestHandler
import json
from urllib.parse import parse_qs, urlsplit
from .authority import PreviewError
from .user_sessions import COOKIE, UserSessions
from .scene_library import decode_scene_request, MAX_SCENE_BYTES, MAX_SCENE_THUMBNAIL_UPLOAD_BYTES
from .terrain_validation import MAX_BYTES as MAX_TERRAIN_BYTES
from .imagery_validation import MAX_BYTES as MAX_IMAGERY_BYTES
from .imagery_uploads import CHUNK_BYTES
from .model_resource_metadata import MAX_METADATA_REQUEST_BYTES
from .simulation_stream import PATH as SIMULATION_STREAM_PATH, event_bytes
from .analysis_media import FULL_PHOTO_REPRESENTATIONS
from .photo_media import ANALYSIS_BATCH, ANALYSIS_PHOTO, MEDIA_PATH, PHOTO_HEADER, PHOTO_ROUTES, TICKET_BYTES, PhotoTickets
from tools.model_probe import strict_json, ProbeError

def handler_type(sessions: UserSessions, origin: str, *, development=False, photo_media_origin=None):
    parsed = urlsplit(origin)
    if (parsed.scheme != ('http' if development else 'https') or not parsed.netloc
            or parsed.path or parsed.query or parsed.fragment or parsed.username
            or development and parsed.hostname != '127.0.0.1'):
        raise ValueError('A fixed HTTPS origin is required')
    cookie_name = 'ontovis_development_session' if development else COOKIE
    media_host, media_tickets = None, None
    if photo_media_origin:
        media = urlsplit(photo_media_origin)
        if (media.scheme != 'https' or not media.hostname or media.netloc != media.hostname
                or photo_media_origin != f'https://{media.hostname}' or media.hostname == parsed.hostname):
            raise ValueError('A distinct HTTPS photo origin is required')
        media_host, media_tickets = media.netloc, PhotoTickets()

    class Handler(BaseHTTPRequestHandler):
        server_version = 'ONTOVis'
        sys_version = ''

        def setup(self):
            super().setup()
            self.connection.settimeout(15)

        def log_message(self, *_args):
            pass  # No request bodies, paths, identities or tokens in access logs.

        def end_headers(self):
            if (media_host and getattr(self, 'path', None) == MEDIA_PATH and hasattr(self, 'headers')
                    and self.headers.get_all('Host') == [media_host]
                    and self.headers.get_all('Origin') == [origin]):
                self.send_header('Access-Control-Allow-Origin', origin)
                self.send_header('Access-Control-Expose-Headers', 'X-Session-Revision, X-Content-SHA256, X-Fixed-Photo-SHA256, Server-Timing')
                self.send_header('Vary', 'Origin')
            super().end_headers()

        def sid(self):
            cookie = SimpleCookie()
            try: cookie.load(self.headers.get('Cookie', ''))
            except CookieError: return None
            value = cookie.get(cookie_name)
            return value.value if value and len(value.value) <= 128 else None

        def reply(self, status, body, *, cookie=None):
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Content-Length',str(len(data)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            if cookie is not None:
                value = f'{cookie_name}={cookie}; Path=/; HttpOnly; SameSite=Strict'
                if not development: value += '; Secure'
                if not cookie: value += '; Max-Age=0'
                self.send_header('Set-Cookie', value)
            if status == 429: self.send_header('Retry-After', '60')
            self.end_headers()
            try: self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError): pass

        def image(self, data, revision, media_type='image/png', sha256=None, fixed_photo_sha256=None, *, photo_encode_ms=None):
            self.send_response(200)
            for key, value in (('Content-Type',media_type), ('Content-Length',str(len(data))),
                               ('Cache-Control','no-store'), ('X-Content-Type-Options','nosniff'),
                               ('X-Session-Revision',revision)):
                self.send_header(key, value)
            if sha256 is not None:
                self.send_header('X-Content-SHA256', sha256)
            if fixed_photo_sha256 is not None:
                self.send_header('X-Fixed-Photo-SHA256', fixed_photo_sha256)
            if photo_encode_ms is not None:
                self.send_header('Server-Timing', f'photo-encode;dur={photo_encode_ms}')
            self.end_headers()
            try: self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError): pass

        def source_image(self, value, *, timed=False):
            return self.image(value['content'], value['sessionRevision'], value['mediaType'], value['sha256'],
                              value.get('fixedPhotoSha256'), photo_encode_ms=value.get('photoEncodeMs') if timed else None)

        def fixed_photo(self):
            if self.path != MEDIA_PATH or self.command not in ('POST', 'OPTIONS'):
                raise PreviewError(404, 'NOT_FOUND')
            if self.headers.get_all('Origin') != [origin]:
                raise PreviewError(403, 'FORBIDDEN')
            if self.command == 'OPTIONS':
                if (self.headers.get_all('Access-Control-Request-Method') != ['POST']
                        or self.headers.get('Access-Control-Request-Headers', '').lower() not in ('', 'content-type')):
                    raise PreviewError(403, 'FORBIDDEN')
                self.send_response(204)
                self.send_header('Access-Control-Allow-Methods', 'POST')
                self.send_header('Access-Control-Allow-Headers', 'Content-Type')
                self.send_header('Cache-Control', 'no-store')
                return self.end_headers()
            if (self.headers.get_all('Transfer-Encoding') or self.headers.get('Cookie')
                    or self.headers.get_all('Content-Type') != ['text/plain']
                    or self.headers.get_all('Content-Length') != [str(TICKET_BYTES)]):
                raise PreviewError(401, 'PHOTO_TICKET_REQUIRED')
            sid, path, payload = media_tickets.consume(self.rfile.read(TICKET_BYTES))
            return self.source_image(sessions.fixed_photo_request(sid, path, payload), timed=True)

        def simulation_stream(self, sid, payload):
            subscription = sessions.simulation_stream(sid, payload)
            try:
                self.connection.settimeout(5)
                self.send_response(200)
                for key, value in (('Content-Type', 'text/event-stream; charset=utf-8'),
                                   ('Cache-Control', 'no-store'), ('X-Accel-Buffering', 'no'),
                                   ('X-Content-Type-Options', 'nosniff'), ('Connection', 'close'),
                                   ('X-Session-Revision', subscription.revision)):
                    self.send_header(key, value)
                self.end_headers()
                self.close_connection = True
                try:
                    for frame in subscription.frames():
                        subscription.check()
                        self.wfile.write(frame)
                        self.wfile.flush()
                except PreviewError as error:
                    self.wfile.write(event_bytes('stream-error', {'code': error.code, 'status': error.status,
                        'sessionRevision': subscription.revision}))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass
            finally:
                subscription.close()

        def dispatch(self):
            hosts, origins = self.headers.get_all('Host', []), self.headers.get_all('Origin', [])
            if media_host and hosts == [media_host]:
                return self.fixed_photo()
            if (len(hosts) != 1 or len(origins) > 1
                    or self.command == 'POST' and len(origins) != 1
                    or self.headers.get('Host') != parsed.netloc
                    or self.headers.get('Origin') not in ((origin,) if self.command == 'POST' else (None,origin))
                    or self.headers.get('Sec-Fetch-Site') not in (None,'none','same-origin')):
                raise PreviewError(403, 'FORBIDDEN')
            parts = urlsplit(self.path)
            query = parse_qs(parts.query, keep_blank_values=True)
            if parts.fragment: raise PreviewError(422, 'INVALID_REQUEST')
            sid = self.sid()
            if self.command == 'GET' and parts.path == '/api/session' and query in ({}, {'activity':['1']}):
                if not sid:
                    sid, row = sessions.anonymous()
                    return self.reply(200, {'state':'signedOut','sessionRevision':row.revision}, cookie=sid)
                try: value = sessions.inspect(sid, activity=bool(query))
                except PreviewError as error:
                    if error.status != 401: raise
                    # Re-bootstrap after expiry/restart. This cookie never grants
                    # engineering access until a version-checked login succeeds.
                    sid, row = sessions.anonymous()
                    return self.reply(200, {'state':'expired','sessionRevision':row.revision}, cookie=sid)
                return self.reply(200, value)
            if self.command == 'GET' and parts.path in ('/api/demo/context','/api/demo/locate'):
                return self.reply(200, sessions.read(sid, parts.path, query))
            attachment_part = parts.path == '/api/workbench/work-orders/attachments/part'
            if self.command == 'POST' and (parts.path == '/api/workbench/imagery/uploads/chunk' or attachment_part) and not query:
                metadata_header = 'X-Work-Order-Part' if attachment_part else 'X-Imagery-Chunk'
                if (self.headers.get_all('Transfer-Encoding') or self.headers.get_all('Content-Type') != ['application/octet-stream']
                        or len(self.headers.get_all('Content-Length', [])) != 1
                        or len(self.headers.get_all(metadata_header, [])) != 1):
                    raise PreviewError(415, 'INVALID_REQUEST')
                try:
                    header = self.headers[metadata_header]; text_length = self.headers['Content-Length']
                    if len(header) > 4096 or not text_length.isascii() or not text_length.isdecimal(): raise ValueError()
                    payload = strict_json(base64.b64decode(header, validate=True)); length = int(text_length)
                    if not isinstance(payload, dict): raise ValueError()
                except (ValueError, UnicodeError, ProbeError):
                    raise PreviewError(422, 'INVALID_REQUEST') from None
                if attachment_part:
                    from .work_order_attachments import PART_BYTES
                    if not 1 <= length <= PART_BYTES: raise PreviewError(413, 'CONTENT_SIZE_LIMIT')
                    return self.reply(200, sessions.work_order_request(sid, parts.path, payload, stream=self.rfile, length=length))
                if not 1 <= length <= CHUNK_BYTES: raise PreviewError(413, 'IMAGERY_LIMIT_EXCEEDED')
                return self.reply(200, sessions.imagery_chunk(sid, payload, self.rfile, length))
            if self.command == 'POST' and parts.path in ('/api/workbench/terrains/upload','/api/workbench/imagery/upload') and not query:
                imagery = parts.path == '/api/workbench/imagery/upload'
                metadata_header = 'X-Imagery-Metadata' if imagery else 'X-Terrain-Metadata'
                if (self.headers.get('Transfer-Encoding') or self.headers.get_all('Transfer-Encoding')
                        or self.headers.get_all('Content-Type') != ['image/tiff']
                        or len(self.headers.get_all('Content-Length', [])) != 1
                        or len(self.headers.get_all(metadata_header, [])) != 1):
                    raise PreviewError(415, 'INVALID_REQUEST')
                try:
                    header = self.headers[metadata_header]
                    if len(header) > 8192: raise ValueError()
                    data = base64.b64decode(header, validate=True)
                    if len(data) > 6144: raise ValueError()
                    payload = strict_json(data)
                    text_length = self.headers['Content-Length']
                    if not text_length.isascii() or not text_length.isdecimal(): raise ValueError()
                    length = int(text_length)
                    if not isinstance(payload, dict): raise ValueError()
                except (ValueError, UnicodeError, ProbeError):
                    raise PreviewError(422, 'INVALID_REQUEST') from None
                if not 8 <= length <= (MAX_IMAGERY_BYTES if imagery else MAX_TERRAIN_BYTES):
                    raise PreviewError(413, 'IMAGERY_LIMIT_EXCEEDED' if imagery else 'TERRAIN_LIMIT_EXCEEDED')
                method = sessions.imagery_upload if imagery else sessions.terrain_upload
                return self.reply(200 if imagery else 202, method(sid, payload, self.rfile, length))
            if self.command == 'POST' and parts.path == '/api/workbench/scenes/thumbnail/upload' and not query:
                if (self.headers.get_all('Transfer-Encoding')
                        or self.headers.get_all('Content-Type') not in (['image/png'], ['image/jpeg'], ['image/webp'])
                        or len(self.headers.get_all('Content-Length', [])) != 1
                        or len(self.headers.get_all('X-Scene-Thumbnail-Metadata', [])) != 1):
                    raise PreviewError(415, 'INVALID_REQUEST')
                try:
                    header = self.headers['X-Scene-Thumbnail-Metadata']
                    if len(header) > 8192: raise ValueError()
                    data = base64.b64decode(header, validate=True)
                    if len(data) > 6144: raise ValueError()
                    payload = strict_json(data)
                    text_length = self.headers['Content-Length']
                    if not text_length.isascii() or not text_length.isdecimal(): raise ValueError()
                    length = int(text_length)
                    if not isinstance(payload, dict): raise ValueError()
                except (ValueError, UnicodeError, ProbeError):
                    raise PreviewError(422, 'INVALID_REQUEST') from None
                if not 16 <= length <= MAX_SCENE_THUMBNAIL_UPLOAD_BYTES:
                    raise PreviewError(413, 'THUMBNAIL_LIMIT_EXCEEDED')
                return self.reply(200, sessions.scene_thumbnail_upload(sid, payload, self.rfile, length))
            if self.command == 'POST' and parts.path in ('/api/workbench/models/upload', '/api/workbench/resources/model/upload') and not query:
                if (self.headers.get_all('Transfer-Encoding') or self.headers.get_all('Content-Type')!=['model/gltf-binary']
                        or len(self.headers.get_all('Content-Length',[]))!=1
                        or len(self.headers.get_all('X-Model-Metadata',[]))!=1): raise PreviewError(415,'INVALID_REQUEST')
                try:
                    header = self.headers['X-Model-Metadata']
                    if len(header)>8192: raise ValueError()
                    data = base64.b64decode(header,validate=True)
                    if len(data)>6144: raise ValueError()
                    payload = strict_json(data)
                    text_length = self.headers['Content-Length']
                    if not text_length.isascii() or not text_length.isdecimal(): raise ValueError()
                    length = int(text_length)
                    if not isinstance(payload,dict): raise ValueError()
                except (ValueError,UnicodeError,ProbeError): raise PreviewError(422,'INVALID_REQUEST') from None
                method = sessions.resource_upload if parts.path.endswith('/resources/model/upload') else sessions.upload
                return self.reply(200,method(sid,payload,self.rfile,length))
            workbench_paths = ('/api/workbench/context','/api/workbench/children','/api/workbench/object','/api/workbench/catalog',
                               '/api/workbench/model','/api/workbench/model/content','/api/workbench/models','/api/workbench/models/binding',
                               '/api/workbench/evidence/resolve','/api/workbench/evidence/content')
            scene_paths = ('/api/workbench/scenes','/api/workbench/scenes/create','/api/workbench/scenes/open',
                           '/api/workbench/scenes/head','/api/workbench/scenes/save','/api/workbench/scenes/check',
                           '/api/workbench/scenes/replacement-check','/api/workbench/scenes/locate','/api/workbench/scenes/merged-bindings',
                           '/api/workbench/scenes/delete','/api/workbench/scenes/restore',
                           '/api/workbench/scenes/thumbnail/content')
            project_paths = ('/api/workbench/projects', '/api/workbench/projects/access', '/api/workbench/regional-catalog')
            from .work_order_routes import WORKFLOW_PATHS
            workflow_paths = tuple('/api/workbench/work-orders/' + suffix for suffix in WORKFLOW_PATHS
                                   if suffix != 'attachments/part')
            work_order_paths = ('/api/workbench/work-orders',) + tuple('/api/workbench/work-orders/' + suffix
                for suffix in ('seed-demo', 'detail', 'action', 'locate', 'diagnosis-history', 'snapshot')) + workflow_paths
            analysis_paths = tuple('/api/workbench/analysis-sessions' + suffix
                                   for suffix in ('', '/create', '/detail', '/save', '/restore', '/revisions', '/trash', '/untrash',
                                                  '/evidence/register', '/evidence/detail', '/evidence/content', '/evidence/batch', '/evidence/preview', '/evidence/relationships', '/evidence/preview-content', '/start', '/copy', '/recommendations', '/history-candidates', '/import-history', '/evidence/register-batch',
                                                  '/link-work-order', '/simulation/catalogue', '/simulation/detail', '/simulation/qualify'))
            assistant_paths=tuple('/api/workbench/assistant/'+action for action in
                ('policy','preview','history','publish','rollback','summary','start','status','cancel','graph','conversations','conversation',
                 'work-order-preview','work-order-apply','model-config','model-config-save','model-catalogue','task-start','task-prepare','task-ack','task-page','task-source','task-source-preview','task-source-content'))
            weather_paths=tuple('/api/workbench/weather/'+action for action in ('config','save','test','current'))
            scene_object_paths = ('/api/workbench/objects/context', '/api/workbench/objects/detail',
                                  '/api/workbench/objects/children', '/api/workbench/objects/evidence/resolve',
                                  '/api/workbench/objects/evidence/related', '/api/workbench/objects/evidence/related/content', '/api/workbench/objects/evidence/content', '/api/workbench/objects/photos/resolve',
                                  '/api/workbench/objects/photos/content')
            equipment_paths=tuple('/api/workbench/equipment'+suffix for suffix in ('','/resolve','/definitions/children','/photo-candidates','/photos/associate',
                '/configurations','/configurations/detail','/configurations/save','/configurations/assign',
                '/applications','/applications/detail','/shared-photos/query','/shared-photos/regions','/shared-photos/content',
                '/materials/models','/materials/candidates','/materials/resolve','/materials/metadata','/materials/content','/attribute-form'))
            legacy_migration_paths = tuple('/api/workbench/scenes/legacy-migration/' + action
                                           for action in ('sources', 'check', 'activate', 'entry'))
            terrain_paths = ('/api/workbench/terrains', '/api/workbench/terrains/job', '/api/workbench/terrains/job/cancel',
                             '/api/workbench/terrains/version', '/api/workbench/terrains/content')
            imagery_paths = ('/api/workbench/imagery', '/api/workbench/imagery/version',
                             '/api/workbench/imagery/content', '/api/workbench/imagery/upload-result',
                             '/api/workbench/imagery/uploads/start', '/api/workbench/imagery/uploads/status',
                             '/api/workbench/imagery/uploads/complete', '/api/workbench/imagery/uploads/cancel')
            public_geo_paths = tuple('/api/workbench/public-geodata/' + action for action in ('start', 'job', 'cancel'))
            resource_paths = ('/api/workbench/resources/models', '/api/workbench/resources/model',
                              '/api/workbench/project-turbine-definitions',
                              '/api/workbench/resources/model/inspection',
                              '/api/workbench/resources/model/upload-job', '/api/workbench/resources/model/upload-job/cancel',
                              '/api/workbench/resources/model/content', '/api/workbench/resources/model/calibrate',
                              '/api/workbench/resources/model/preserve-legacy-display',
                              '/api/workbench/resources/uses', '/api/workbench/resources/models/legacy',
                              '/api/workbench/resources/model/import-existing',
                              '/api/workbench/resources/model/metadata', '/api/workbench/resources/model/metadata/save',
                              '/api/workbench/resources/model/info/save',
                              '/api/workbench/resources/model/delete', '/api/workbench/resources/model/restore',
                              '/api/workbench/resources/model/thumbnail', '/api/workbench/resources/model/thumbnail/ensure',
                              '/api/workbench/resources/model/thumbnail/content')
            if self.command != 'POST' or parts.path not in ('/api/session/login','/api/session/logout', SIMULATION_STREAM_PATH, *project_paths, *analysis_paths, *assistant_paths, *weather_paths, *work_order_paths, *workbench_paths, *scene_paths, *scene_object_paths, *equipment_paths, *legacy_migration_paths, *terrain_paths, *imagery_paths, *public_geo_paths, *resource_paths) or query:
                raise PreviewError(404, 'NOT_FOUND')
            if (self.headers.get_all('Transfer-Encoding') or len(self.headers.get_all('Content-Type', [])) != 1
                    or self.headers.get('Content-Type','').split(';')[0].strip() != 'application/json'):
                raise PreviewError(415, 'INVALID_REQUEST')
            if len(self.headers.get_all('Content-Length', [])) != 1:
                raise PreviewError(422, 'INVALID_REQUEST')
            try: length = int(self.headers.get('Content-Length','0'))
            except ValueError: raise PreviewError(422, 'INVALID_REQUEST') from None
            large_scene = parts.path in ('/api/workbench/equipment/configurations/save','/api/workbench/scenes/save', '/api/workbench/scenes/check',
                                         '/api/workbench/scenes/replacement-check',
                                         '/api/workbench/scenes/legacy-migration/check',
                                         '/api/workbench/scenes/legacy-migration/activate')
            metadata_save = parts.path == '/api/workbench/resources/model/metadata/save'
            limit = (MAX_SCENE_BYTES if large_scene else MAX_METADATA_REQUEST_BYTES if metadata_save else
                     1048576 if parts.path == '/api/workbench/assistant/task-start' else
                     270336 if parts.path in ('/api/workbench/analysis-sessions/create', '/api/workbench/analysis-sessions/save', '/api/workbench/analysis-sessions/copy',
                                             '/api/workbench/analysis-sessions/import-history', '/api/workbench/analysis-sessions/evidence/register-batch',
                                             '/api/workbench/assistant/task-start','/api/workbench/assistant/task-prepare','/api/workbench/assistant/task-ack') else
                     32768 if parts.path in (*weather_paths, *workflow_paths, '/api/workbench/work-orders/action', '/api/workbench/assistant/work-order-apply') else
                     16384 if parts.path in (SIMULATION_STREAM_PATH, *analysis_paths, *assistant_paths, *work_order_paths, *workbench_paths, *scene_paths, *scene_object_paths, *equipment_paths, *legacy_migration_paths, *terrain_paths, *imagery_paths, *resource_paths) else 4096)
            if not 0 < length <= limit:
                raise PreviewError(413, 'SCENE_LIMIT_EXCEEDED' if large_scene else 'INVALID_REQUEST')
            try:
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise PreviewError(422, 'INVALID_REQUEST')
                payload = decode_scene_request(raw) if parts.path in scene_paths else strict_json(raw)
            except (ValueError, UnicodeError, ProbeError): raise PreviewError(422, 'INVALID_REQUEST') from None
            if not isinstance(payload, dict): raise PreviewError(422, 'INVALID_REQUEST')
            photo_format = self.headers.get(PHOTO_HEADER)
            if (media_tickets and len(raw) <= 2048 and parts.path in PHOTO_ROUTES
                    and photo_format in FULL_PHOTO_REPRESENTATIONS and payload.get('representation') == photo_format):
                revision = sessions.authorize_photo_ticket(sid, payload)
                return self.reply(200, {'photoTicket': media_tickets.issue(sid, parts.path, payload), 'sessionRevision': revision})
            if parts.path == SIMULATION_STREAM_PATH:
                return self.simulation_stream(sid, payload)
            if parts.path in project_paths:
                return self.reply(200, sessions.projects_request(sid, parts.path, payload))
            if parts.path in assistant_paths:
                value=sessions.assistant_request(sid,parts.path,payload)
                if parts.path.endswith('/task-source-content'):
                    return self.image(value['content'],value['sessionRevision'],value['mediaType'],value['sha256'])
                return self.reply(200,value)
            if parts.path in weather_paths:
                return self.reply(200,sessions.weather_request(sid,parts.path,payload))
            if parts.path in analysis_paths:
                value = sessions.analysis_request(sid, parts.path, payload)
                if media_tickets and parts.path == ANALYSIS_BATCH and photo_format in FULL_PHOTO_REPRESENTATIONS:
                    for item in value['items']:
                        if item.get('sourceKind') == 'photo' and item.get('availability') == 'available':
                            request = {key: payload[key] for key in ('projectRef','expectedSessionRevision','analysisSessionId')}
                            request.update(evidenceRefId=item['evidenceRefId'], representation=photo_format)
                            item['photoTicket'] = media_tickets.issue(sid, ANALYSIS_PHOTO, request)
                if parts.path.endswith(('/evidence/content', '/evidence/preview-content')):
                    return self.source_image(value)
                return self.reply(200, value)
            if parts.path in work_order_paths:
                value = sessions.work_order_request(sid, parts.path, payload)
                if parts.path.endswith('/attachments/content') or 'content' in value and parts.path.endswith('/analysis-source'):
                    return self.source_image(value)
                return self.reply(200, value)
            if parts.path in equipment_paths:
                value=sessions.equipment_request(sid,parts.path,payload)
                if parts.path.endswith(('/shared-photos/content','/materials/content')):
                    return self.source_image(value)
                return self.reply(200,value)
            if parts.path in scene_paths:
                value = sessions.scene_request(sid, parts.path, payload)
                if parts.path == '/api/workbench/scenes/thumbnail/content':
                    return self.image(value['content'], value['sessionRevision'], value['mediaType'], value['sha256'])
                return self.reply(200, value)
            if parts.path in legacy_migration_paths:
                return self.reply(200, sessions.legacy_migration_request(sid, parts.path, payload))
            if parts.path in scene_object_paths:
                value = sessions.scene_object_request(sid, parts.path, payload)
                if parts.path.endswith(('/evidence/content','/evidence/related/content')):
                    return self.image(value['content'], value['sessionRevision'], 'image/png', value['imageSha256'])
                if parts.path.endswith('/photos/content'):
                    return self.source_image(value)
                return self.reply(200, value)
            if parts.path in resource_paths:
                value = sessions.resource_request(sid, parts.path, payload)
                if parts.path == '/api/workbench/resources/model/thumbnail/content':
                    return self.image(value['content'], value['sessionRevision'], 'image/png', value['sha256'])
                if parts.path.endswith('/content'):
                    return self.image(value['content'], value['sessionRevision'], 'model/gltf-binary', value['sha256'])
                return self.reply(200, value)
            if parts.path in terrain_paths:
                value = sessions.terrain_request(sid, parts.path, payload)
                if parts.path.endswith('/content'):
                    return self.image(value['content'], value['sessionRevision'], 'application/octet-stream', value['sha256'])
                return self.reply(200, value)
            if parts.path in public_geo_paths:
                return self.reply(202 if parts.path.endswith('/start') else 200, sessions.public_geodata_request(sid, parts.path, payload))
            if parts.path in imagery_paths:
                value = sessions.imagery_request(sid, parts.path, payload)
                if parts.path.endswith('/content'):
                    return self.image(value['content'], value['sessionRevision'], 'image/png', value['sha256'])
                return self.reply(200, value)
            if parts.path=='/api/workbench/models/binding': return self.reply(200,sessions.save_binding(sid,payload))
            if parts.path in workbench_paths:
                value = sessions.read(sid, parts.path, payload)
                if parts.path in ('/api/workbench/evidence/content','/api/workbench/model/content'):
                    return self.image(value['content'], value['sessionRevision'],
                                      'model/gltf-binary' if parts.path.endswith('/model/content') else 'image/png')
                return self.reply(200, value)
            if parts.path.endswith('/login'):
                client = self.client_address[0] if development else self.headers.get('X-Vis-Client-IP','loopback')[:128]
                new_sid, value = sessions.login(sid, payload, client)
                return self.reply(200, value, cookie=new_sid)
            if set(payload) != {'expectedSessionRevision'}: raise PreviewError(422, 'INVALID_REQUEST')
            sessions.logout(sid, payload['expectedSessionRevision'])
            return self.reply(200, {'state':'signedOut'}, cookie='')

        def do_GET(self):
            self.handle_request()

        def do_POST(self):
            self.handle_request()

        def do_OPTIONS(self):
            self.handle_request()

        def handle_request(self):
            try: self.dispatch()
            except PreviewError as error: self.reply(error.status, {'code':error.code})
            except (TimeoutError, ConnectionError, OSError): self.reply(504, {'code':'SOURCE_UNAVAILABLE'})
            except Exception: self.reply(502, {'code':'SOURCE_UNAVAILABLE'})

    return Handler

