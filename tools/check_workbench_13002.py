"""Run the 13002 browser regression before and after a workbench release."""
from contextlib import contextmanager
from datetime import datetime, timezone
from email.parser import BytesParser
from hashlib import sha256
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from secrets import token_urlsafe
from threading import Thread
from urllib.parse import urlsplit
from uuid import uuid4
import argparse
import json
import os
import re
import subprocess

from apps.api.user_sessions import COOKIE

SCRIPTS = Path(__file__).resolve().parents[1]/'tests/browser'
USERNAME_ENV = 'ONTOVIS_RELEASE_USERNAME'
PASSWORD_ENV = 'ONTOVIS_RELEASE_PASSWORD'


def verify(condition, message):
    if not condition:
        raise RuntimeError(message)


def add_release_arguments(parser):
    def commit(value):
        if not re.fullmatch('[a-f0-9]{40}', value):
            raise argparse.ArgumentTypeError('expected a full 40-character git SHA')
        return value

    parser.add_argument('--release', required=True, type=commit, help='Expected frontend release')
    parser.add_argument('--backend-release', type=commit,
                        help='Expected backend for public checks (defaults to --release)')


def verify_public_versions(health, frontend_release, backend_release=None):
    verify(health.get('status')=='ok' and health.get('frontendRelease')==frontend_release
           and health.get('backendRelease')==(backend_release or frontend_release),
           'The public site does not serve the expected frontend and backend releases')


class BrowserCheck:
    def __init__(self, cli, output, browser):
        self.cli, self.output, self.browser = cli, output, browser
        self.prefix = 'ontovis-13002-' + uuid4().hex[:12]
        self.sessions = set()
        self.env = {k:v for k,v in os.environ.items() if k not in (USERNAME_ENV, PASSWORD_ENV)}

    def call(self, role, *args, timeout=110):
        result = subprocess.run([self.cli, '-s='+self.prefix+'-'+role, *args], cwd=self.output,
                                env=self.env, capture_output=True, text=True, timeout=timeout)
        output = result.stdout
        if result.returncode or re.search(r'^### Error', output, re.M):
            detail = output.split('### Ran Playwright code')[0].strip()
            detail = re.sub(r'http://127\.0\.0\.1:\d+/[\w-]+', '[local handoff]', detail)
            raise RuntimeError(f'Browser check failed for {role}. {detail[-1500:]}')
        return output

    def open(self, role):
        self.call(role, 'open', 'about:blank', '--browser='+self.browser)
        self.sessions.add(role)

    @contextmanager
    def session(self, role):
        self.open(role)
        try:
            yield
        finally:
            self.close_role(role)

    def run(self, role, script, *args):
        arguments = ''.join(','+json.dumps(value,ensure_ascii=False) for value in args)
        result = self.call(role, 'run-code', f'async page=>({script})(page{arguments})', timeout=180)
        if '### Result\n' in result:
            return json.loads(result.split('### Result\n',1)[1].split('\n###',1)[0])
        return None

    def close_role(self, role):
        self.call(role, 'close', timeout=20)
        self.sessions.remove(role)

    def close(self):
        failures = []
        for role in tuple(self.sessions):
            try:
                self.close_role(role)
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                failures.append(error)
        if failures:
            raise failures[0]


def isolated(browser, dist):
    from tests.work_order_13002_fixture import browser_site

    script = (SCRIPTS/'work_order_13002.js').read_text()
    roles = {'create':'manager','treat':'handler','reuse-two':'reuse','revoke':'handler','archive':'manager','view':'viewer'}
    results = {}
    with browser_site(dist) as (facts, revoke, prepare_reuse, verify_original):
        for phase, role in roles.items():
            if role not in browser.sessions:
                browser.open(role)
            if phase == 'revoke':
                revoke()
            if phase == 'reuse-two':
                facts.update(prepare_reuse())
            row = browser.run(role, script, facts, phase)
            verify(isinstance(row,dict), f'Missing {phase} receipt')
            if phase == 'reuse-two':
                row.update(verify_original())
            for key in ('orderId','initialSha256','recordId','replayBody'):
                if key in row:
                    facts[key] = row[key]
            results[phase] = {k:v for k,v in row.items() if k != 'replayBody'}
            print(f'13002 {phase} passed',flush=True)
    return results


@contextmanager
def signed_in(origin, release, backend_release=None):
    jar = SimpleCookie()
    env = {k:v for k,v in os.environ.items() if k not in (USERNAME_ENV, PASSWORD_ENV)}

    def request(path, payload=None):
        options = [('url',origin+path),('max-time','35'),('header','Accept: application/json')]
        if COOKIE in jar:
            options.append(('cookie',f'{COOKIE}={jar[COOKIE].coded_value}'))
        if payload is not None:
            options.extend([('header','Origin: '+origin),('header','Content-Type: application/json'),
                            ('data-binary',json.dumps(payload))])
        config = '\n'.join(key+' = '+json.dumps(value) for key,value in options)+'\n'
        result = subprocess.run(['curl','--disable','--silent','--show-error','--include',
                                 '--suppress-connect-headers','--config','-'],
                                input=config.encode(),env=env,capture_output=True,timeout=40)
        verify(result.returncode==0, f'{path} failed to connect')
        headers,separator,body = result.stdout.partition(b'\r\n\r\n')
        verify(separator, f'{path} did not return HTTP headers')
        line,_,fields = headers.partition(b'\r\n')
        status = line.decode('ascii',errors='replace').split()
        verify(len(status)>=2 and status[1]=='200', f'{path} returned {line.decode("ascii",errors="replace")}')
        for value in BytesParser().parsebytes(fields+b'\r\n\r\n').get_all('Set-Cookie',[]):
            jar.load(value)
        return json.loads(body)

    verify_public_versions(request('/health'),release,backend_release)
    session = request('/api/session')
    active = request('/api/session/login',dict(username=os.environ[USERNAME_ENV],password=os.environ[PASSWORD_ENV],
                                               expectedSessionRevision=session['sessionRevision']))
    verify(active.get('state')=='active','The release-check account could not sign in')
    try:
        cookie = jar.get(COOKIE)
        verify(cookie and cookie['secure'] and cookie.value, 'The public site did not issue an authenticated session')
        yield [dict(name=COOKIE,value=cookie.value,url=origin,httpOnly=True,secure=True,sameSite='Strict')]
    finally:
        request('/api/session/logout', dict(expectedSessionRevision=active['sessionRevision']))


@contextmanager
def cookie_handoff(cookies):
    path = '/'+token_urlsafe(32)
    body = json.dumps(cookies).encode()

    class Bridge(BaseHTTPRequestHandler):
        def log_message(self,*_args):
            pass

        def do_GET(self):
            nonlocal body
            if self.path != path or not body:
                return self.send_error(404)
            payload,body = body,b''
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Length',str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with HTTPServer(('127.0.0.1',0),Bridge) as server:
        thread = Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'+path
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def public_browser(browser, origin, release, backend_release=None):
    with signed_in(origin,release,backend_release) as cookies:
        browser.open('public')
        with cookie_handoff(cookies) as url:
            browser.run('public', """async (page,url)=>{
              const response=await page.request.get(url);
              if(!response.ok())throw Error('Could not transfer browser session');
              await page.context().addCookies(await response.json());
            }""", url)
        yield 'public'


def public_13002(browser, role, origin, release, index_sha=None, backend_release=None):
    return browser.run(role,(SCRIPTS/'work_order_13002_public.js').read_text(),
                       dict(origin=origin,release=release,backendRelease=backend_release or release,indexSha256=index_sha))


def public(browser, origin, release, index_sha=None, backend_release=None):
    with public_browser(browser,origin,release,backend_release) as role:
        return public_13002(browser,role,origin,release,index_sha,backend_release)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=('candidate','public'))
    add_release_arguments(parser)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--playwright-cli',default='playwright-cli')
    parser.add_argument('--browser',default='chrome')
    parser.add_argument('--dist',type=Path)
    parser.add_argument('--origin',default='https://testvis.ontobase.ai')
    args = parser.parse_args()
    if args.mode=='candidate' and (args.dist is None or not os.environ.get('ONTOVIS_ANALYSIS_TEST_DATABASE_URL')):
        parser.error('Candidate check requires --dist and a disposable ONTOVIS_ANALYSIS_TEST_DATABASE_URL')
    origin = args.origin.rstrip('/')
    parsed = urlsplit(origin)
    if args.mode=='public' and (parsed.scheme!='https' or not parsed.hostname or parsed.username
            or parsed.path or parsed.query or parsed.fragment or not os.environ.get(USERNAME_ENV)
            or not os.environ.get(PASSWORD_ENV)):
        parser.error('Public check requires an HTTPS origin and the release-check account in the environment')
    output = args.output.resolve()
    output.mkdir(parents=True,exist_ok=True)
    cli = str(Path(args.playwright_cli).resolve()) if '/' in args.playwright_cli else args.playwright_cli
    browser = BrowserCheck(cli,output,args.browser)
    receipt = dict(mode=args.mode,release=args.release,recordedAt=datetime.now(timezone.utc).isoformat(),passed=False)
    try:
        try:
            if args.mode=='candidate':
                results = isolated(browser,args.dist)
                receipt['indexSha256'] = sha256((args.dist/'index.html').read_bytes()).hexdigest()
            else:
                receipt['expectedBackendRelease'] = args.backend_release or args.release
                results = public(browser,origin,args.release,backend_release=args.backend_release)
        finally:
            browser.close()
        verify(bool(results),'Missing browser check results')
        receipt.update(passed=True,results=results)
    finally:
        (output/'13002-release-check.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')
    print('13002 browser check passed',flush=True)


if __name__ == '__main__':
    main()
