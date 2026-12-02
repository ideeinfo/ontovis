"""Read the project's existing OntoBase processing tasks and their current status."""
import json
from datetime import datetime
from urllib.parse import urlencode
from uuid import UUID

from .assistant_store import digest, identifier, require
from .assistant_summaries import redact

KINDS = {'drawing_batch','drawing_recognition','drawing_import','document_batch','document_source',
         'document_generation','photo','knowledge_import','knowledge_release'}
STATES = {'queued','running','awaiting_input','completed','failed','cancelled','unknown'}
RESULTS = {'not_formed','applied','pending_review','available','source_ready','published','superseded','withdrawn'}
PAGE_SIZE = 6


def domain(kind):
    return 'drawing' if kind in ('drawing_recognition','drawing_import') else kind


def source_id(value):
    try:
        valid = type(value) is str and str(UUID(value)) == value
    except ValueError:
        valid = False
    require(valid, 'SOURCE_UNAVAILABLE', 502)
    return value


def task_row(item):
    require(type(item) is dict and all(type(item.get(key)) is str for key in ('kind','state','result_state'))
            and item['kind'] in KINDS and item['state'] in STATES and item['result_state'] in RESULTS
            and type(item.get('source_available')) is bool
            and item.get('domain', domain(item['kind'])) == domain(item['kind']), 'SOURCE_UNAVAILABLE', 502)
    title = item.get('title') if item['source_available'] else None
    title = title.strip()[:200] if isinstance(title, str) and title.strip() else '资料处理任务'
    row = dict(kind='processing_task', title=title, identifier=source_id(item.get('id')), version='',
               reason='OntoBase 处理进度', simulated=False, state=item['state'],
               resultState=item['result_state'], processingKind=item['kind'])
    done, total = item.get('completed_units'), item.get('total_units')
    if type(done) is int and type(total) is int and 0 <= done <= total:
        row.update(completedUnits=done, totalUnits=total)
    if item['source_available'] and item.get('document_id') and item.get('version_id'):
        row['documentPreview'] = dict(documentId=source_id(item['document_id']),
                                      contentVersionId=source_id(item['version_id']), title=title)
    return row


def boundary_of(row):
    return digest([domain(row['processingKind']), row['identifier']])


def page(reader, allowed, needle, cursor=0, boundary=None):
    require('document' in allowed, 'ASSISTANT_TOOL_NOT_ALLOWED', 403)
    require(type(needle) is str and len(needle) <= 200 and '\0' not in needle)
    require(type(cursor) is int and 0 <= cursor <= 2**53-1)
    require((cursor == 0 and boundary is None) or
            (cursor > 0 and type(boundary) is str and len(boundary) == 64 and
             all(ch in '0123456789abcdef' for ch in boundary)))
    # OntoBase pages a live queue by offset. Re-read the preceding task to catch
    # shifts at the page boundary before showing a potentially skipped queue entry.
    offset, limit = (cursor-1, PAGE_SIZE+1) if cursor else (0, PAGE_SIZE)
    path = reader.prefix + '/processing-tasks?' + urlencode(dict(q=needle.strip(), cursor=offset, limit=limit))
    value = reader._request('GET', path)
    require(type(value) is dict and type(value.get('items')) is list and len(value['items']) <= limit
            and 'next_cursor' in value, 'SOURCE_UNAVAILABLE', 502)
    next_cursor = value['next_cursor']
    require(next_cursor is None or type(next_cursor) is int and next_cursor == offset+limit and len(value['items']) == limit,
            'SOURCE_UNAVAILABLE', 502)
    rows = [task_row(item) for item in value['items']]
    require(len({(domain(row['processingKind']),row['identifier']) for row in rows}) == len(rows), 'SOURCE_UNAVAILABLE', 502)
    if cursor:
        require(rows and boundary_of(rows[0]) == boundary, 'PROCESSING_TASK_LIST_CHANGED', 409)
        rows = rows[1:]
    next_boundary = boundary_of(rows[-1]) if next_cursor is not None and rows else None
    require(next_cursor is None or next_boundary is not None, 'SOURCE_UNAVAILABLE', 502)
    return dict(items=[row for row in rows if row['processingKind'] != 'photo' or 'photo' in allowed],
                cursor=cursor, nextCursor=next_cursor, nextBoundary=next_boundary)


def detail(reader, allowed, kind, identity):
    require('document' in allowed and (kind != 'photo' or 'photo' in allowed), 'ASSISTANT_TOOL_NOT_ALLOWED', 403)
    require(type(kind) is str and kind in KINDS)
    identifier(identity)
    value = reader._request('GET', reader.prefix + '/processing-tasks/' + domain(kind) + '/' + identity)
    require(type(value) is dict and type(value.get('item')) is dict, 'SOURCE_UNAVAILABLE', 502)
    item = value['item']
    row = task_row(item)
    require(row['identifier'] == identity and row['processingKind'] == kind, 'SOURCE_UNAVAILABLE', 502)
    if item['source_available']:
        row['processingTarget'] = dict(ontobaseConnectionId=reader.connection_id, projectCode=reader.project_code,
                                       domain=domain(kind))
    for source, target in [('submitted_at','submittedAt'), ('updated_at','updatedAt'), ('completed_at','completedAt')]:
        if item.get(source) is not None:
            try:
                stamp = datetime.fromisoformat(item[source])
            except (TypeError, ValueError):
                continue
            if stamp.tzinfo is not None:
                row[target] = stamp.isoformat()
    return row


def query(tools, needle):
    result = tools.read(lambda:page(tools.reader.reader, tools.allowed, needle))
    records = []
    for row in result['items']:
        tools.results.append({**row, 'key':'R'+str(len(tools.results)+1)})
        records.append([redact(row['title'],tools.private)[:30],row['processingKind'],row['state'],row['resultState'],
                        row.get('completedUnits'),row.get('totalUnits')])
    scope = 'OntoBase 任务读取记录，分别列出处理状态和结果状态。'
    more = result['nextCursor'] is not None
    tools.trace.append(dict(tool='processing_tasks',state='complete',count=len(records),scope=scope,query=needle,truncated=more))
    summary = json.dumps(dict(scope=scope,columns=['标题','任务类型','处理状态','结果状态','已完成','总数'],
                              more=more,items=records),ensure_ascii=False,separators=(',',':'))
    observation = (f'本次查得 {len(records)} 条任务。结果卡分别列出处理状态和结果状态。'
                   if records else '本页没有可显示的匹配任务。')
    tools.catalogue_source('document',summary,observation)
