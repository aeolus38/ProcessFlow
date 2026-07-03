#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
server.py — 팀 업무 프로세스 자동화 시스템 데이터 서버
=======================================================
정적 파일 서빙 + 저장 API 를 하나로 합친 단일 파일 서버 (표준 라이브러리만 사용).

실행:
    python3 server.py [포트]        # 기본 8080
    예) python3 server.py 8081

API:
    GET  /api/snapshot   전체 데이터(key→value 문자열)를 JSON 으로 반환
    POST /api/set        {"key": "...", "value": "..."}  저장
    POST /api/del        {"key": "..."}                   삭제

저장 구조 (사람이 읽을 수 있는 파일 기반):
    data/_site.json                 메타/워크플로우/VOC 등 사이트 공용 키
    data/procs/<이름>__<pid>.html   프로세스 1건 = HTML 1개
                                    (요약 화면 + <script id="pfb-data"> 원본 JSON 내장)

프로세스 HTML 파일이 곧 DB 원본이므로, data/ 폴더만 복사하면 백업 완료.
동시 편집은 마지막 저장이 이기는(last-write-wins) 방식 — 쓰기는 파일락으로 직렬화됨.
"""
import json
import os
import re
import shutil
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
PROCS = os.path.join(DATA, 'procs')
SITE = os.path.join(DATA, '_site.json')
LOCK = threading.Lock()

os.makedirs(PROCS, exist_ok=True)

# ---------------------------------------------------------------- 파일 유틸
def _atomic_write(path, text):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(tmp, path)

def _load_site():
    try:
        with open(SITE, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}

def _save_site(d):
    _atomic_write(SITE, json.dumps(d, ensure_ascii=False, indent=1))

def _safe_name(s):
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '', str(s)).strip()
    return s[:80] or 'proc'

def _proc_file(pid):
    """pid 로 기존 프로세스 파일 경로를 찾는다 (없으면 None)."""
    for fn in os.listdir(PROCS):
        if fn.endswith('__' + pid + '.html'):
            return os.path.join(PROCS, fn)
    return None

def _load_proc(pid):
    """프로세스 HTML 에 내장된 JSON 을 읽는다."""
    p = _proc_file(pid)
    if not p:
        return {'doc': None, 'verindex': None, 'versions': {}}
    try:
        with open(p, encoding='utf-8') as f:
            src = f.read()
        m = re.search(r'<script type="application/json" id="pfb-data">(.*?)</script>',
                      src, re.S)
        if m:
            d = json.loads(m.group(1).replace('<\\/', '</'))
            d.setdefault('versions', {})
            return d
    except Exception as e:
        print('[server] 프로세스 파일 파싱 실패:', p, e)
    return {'doc': None, 'verindex': None, 'versions': {}}

def _proc_name(pid):
    """_site.json 의 meta 에서 프로세스 이름/팀을 찾는다."""
    site = _load_site()
    try:
        meta = json.loads(site.get('pfbdb:meta', 'null')) or {}
        for p in meta.get('processes', []):
            if p.get('id') == pid:
                return p.get('name') or pid, p.get('team') or ''
    except Exception:
        pass
    return pid, ''

def _esc(s):
    return (str(s).replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;').replace('"', '&quot;'))

def _save_proc(pid, d):
    """프로세스 데이터를 사람이 읽을 수 있는 standalone HTML 로 기록."""
    name, team = _proc_name(pid)
    old = _proc_file(pid)
    path = os.path.join(PROCS, _safe_name(name) + '__' + pid + '.html')

    doc = d.get('doc')
    verindex = d.get('verindex') or []
    versions = d.get('versions') or {}
    steps = (doc or {}).get('steps') or []
    orgs = (doc or {}).get('orgs') or []

    payload = json.dumps(d, ensure_ascii=False).replace('</', '<\\/')
    ver_rows = ''.join(
        '<tr><td>v{n}</td><td>{c}</td><td>{t}</td></tr>'.format(
            n=_esc(v.get('n', '')), c=_esc(v.get('comment', '') or '—'),
            t=time.strftime('%Y-%m-%d %H:%M', time.localtime((v.get('time') or 0) / 1000))
            if v.get('time') else '')
        for v in verindex) or '<tr><td colspan="3">저장된 버전 없음</td></tr>'

    html = '''<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8">
<title>{name} — 프로세스 데이터</title>
<style>
 body{{font-family:'Malgun Gothic',sans-serif;max-width:760px;margin:40px auto;padding:0 16px;color:#1a1a2e}}
 h1{{font-size:22px;border-bottom:2px solid #4a5aef;padding-bottom:8px}}
 .meta{{color:#666;font-size:13px;margin-bottom:20px}}
 table{{border-collapse:collapse;width:100%;font-size:13px}}
 th,td{{border:1px solid #ddd;padding:6px 10px;text-align:left}}
 th{{background:#f4f5ff}}
 .note{{background:#fff8e1;border:1px solid #ffd54f;border-radius:6px;padding:10px 14px;font-size:13px;margin:18px 0}}
 a.btn{{display:inline-block;background:#4a5aef;color:#fff;padding:8px 16px;border-radius:6px;text-decoration:none;font-size:14px;margin-top:8px}}
</style></head><body>
<h1>{name}</h1>
<div class="meta">팀: {team} · 프로세스 ID: {pid} · 조직 {norgs}개 · Step {nsteps}개 · 이 파일 갱신: {now}</div>
<div class="note">이 파일은 <b>프로세스 데이터 원본(저장소)</b>입니다. 서버(server.py)가 저장할 때마다 자동 생성되므로
직접 수정하지 마세요. 편집은 아래 버튼으로 프로세스 플로우 보드에서 하세요.</div>
<a class="btn" href="#" onclick="try{{localStorage.setItem('pfbdb:current',JSON.stringify('{pid}'))}}catch(e){{}};location.href='../../{board}';return false">프로세스 플로우 보드에서 열기 →</a>
<h2 style="font-size:16px;margin-top:28px">버전 이력</h2>
<table><tr><th>버전</th><th>코멘트</th><th>저장 시각</th></tr>{ver_rows}</table>
<script type="application/json" id="pfb-data">{payload}</script>
</body></html>'''.format(
        name=_esc(name), team=_esc(team) or '—', pid=_esc(pid),
        norgs=len(orgs), nsteps=len(steps),
        now=time.strftime('%Y-%m-%d %H:%M:%S'),
        board='%ED%94%84%EB%A1%9C%EC%84%B8%EC%8A%A4%20%ED%94%8C%EB%A1%9C%EC%9A%B0%20%EB%B3%B4%EB%93%9C.dc.html',
        ver_rows=ver_rows, payload=payload)

    _atomic_write(path, html)
    if old and os.path.abspath(old) != os.path.abspath(path):
        try:
            os.remove(old)  # 프로세스명 변경 시 옛 파일 정리
        except OSError:
            pass

def _delete_proc_if_empty(pid, d):
    if d.get('doc') is None and not (d.get('verindex') or []) and not d.get('versions'):
        p = _proc_file(pid)
        if p:
            try:
                os.remove(p)
            except OSError:
                pass
        return True
    return False

# ---------------------------------------------------------------- 키 라우팅
PROC_RE = re.compile(r'^pfbdb:(proc|verindex):([^:]+)$')
VER_RE = re.compile(r'^pfbdb:ver:([^:]+):(\d+)$')

def api_set(key, value):
    with LOCK:
        m = PROC_RE.match(key)
        v = VER_RE.match(key)
        if m:
            pid = m.group(2)
            d = _load_proc(pid)
            d['doc' if m.group(1) == 'proc' else 'verindex'] = json.loads(value)
            _save_proc(pid, d)
        elif v:
            pid, n = v.group(1), v.group(2)
            d = _load_proc(pid)
            d.setdefault('versions', {})[n] = json.loads(value)
            _save_proc(pid, d)
        else:
            site = _load_site()
            site[key] = value
            _save_site(site)
            # 프로세스명이 바뀌었을 수 있으므로 meta 저장 시 파일명 동기화
            if key == 'pfbdb:meta':
                try:
                    meta = json.loads(value) or {}
                    for p in meta.get('processes', []):
                        pid = p.get('id')
                        if pid and _proc_file(pid):
                            _save_proc(pid, _load_proc(pid))
                except Exception:
                    pass

def api_del(key):
    with LOCK:
        m = PROC_RE.match(key)
        v = VER_RE.match(key)
        if m:
            pid = m.group(2)
            d = _load_proc(pid)
            d['doc' if m.group(1) == 'proc' else 'verindex'] = None
            if not _delete_proc_if_empty(pid, d):
                _save_proc(pid, d)
        elif v:
            pid, n = v.group(1), v.group(2)
            d = _load_proc(pid)
            d.get('versions', {}).pop(n, None)
            if not _delete_proc_if_empty(pid, d):
                _save_proc(pid, d)
        else:
            site = _load_site()
            site.pop(key, None)
            _save_site(site)

def api_snapshot():
    with LOCK:
        out = dict(_load_site())
        for fn in os.listdir(PROCS):
            if not fn.endswith('.html'):
                continue
            pid = fn[:-5].rsplit('__', 1)[-1]
            d = _load_proc(pid)
            if d.get('doc') is not None:
                out['pfbdb:proc:' + pid] = json.dumps(d['doc'], ensure_ascii=False)
            if d.get('verindex') is not None:
                out['pfbdb:verindex:' + pid] = json.dumps(d['verindex'], ensure_ascii=False)
            for n, snap in (d.get('versions') or {}).items():
                out['pfbdb:ver:%s:%s' % (pid, n)] = json.dumps(snap, ensure_ascii=False)
        return out

# ---------------------------------------------------------------- HTTP 핸들러
class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=BASE, **kw)

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.split('?')[0] == '/api/snapshot':
            return self._json(200, api_snapshot())
        return super().do_GET()

    def do_POST(self):
        path = self.path.split('?')[0]
        if path not in ('/api/set', '/api/del'):
            return self._json(404, {'error': 'not found'})
        try:
            n = int(self.headers.get('Content-Length', 0))
            req = json.loads(self.rfile.read(n).decode('utf-8'))
            key = req['key']
            if not isinstance(key, str) or not key.startswith('pfbdb'):
                return self._json(400, {'error': 'bad key'})
            if path == '/api/set':
                api_set(key, str(req.get('value', '')))
            else:
                api_del(key)
            return self._json(200, {'ok': True})
        except Exception as e:
            print('[server] API 오류:', e)
            return self._json(500, {'error': str(e)})

    def log_message(self, fmt, *args):
        if '/api/' in (args[0] if args else ''):
            return  # API 로그는 생략(콘솔 소음 줄이기)
        super().log_message(fmt, *args)


if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    print('팀 업무 프로세스 자동화 시스템 서버')
    print('  문서 루트 :', BASE)
    print('  데이터    :', DATA)
    print('  접속      : http://<서버IP>:%d/index.html' % port)
    ThreadingHTTPServer(('0.0.0.0', port), Handler).serve_forever()
