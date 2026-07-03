/* ============================================================
 * store.js — 서버 연동 스토리지 계층 (localStorage 대체)
 *
 * 동작 방식
 *   1. 페이지 로드 시 동기 XHR로 /api/snapshot 을 받아
 *      전체 데이터를 메모리에 적재한다. (앱 로직은 동기 접근 유지)
 *   2. PFB.getItem  → 메모리에서 즉시 반환
 *      PFB.setItem  → 메모리 갱신 + 서버에 비동기 POST (순서 보장 큐)
 *      PFB.removeItem → 메모리 삭제 + 서버에 비동기 POST
 *   3. LOCAL_KEYS 에 있는 키(개인 상태)는 서버로 보내지 않고
 *      각자의 브라우저 localStorage 에만 저장한다.
 *
 * 서버(server.py)가 꺼져 있으면 경고를 띄우고 localStorage 로
 * 폴백한다(읽기/쓰기 모두). 이 경우 저장 내용은 공유되지 않는다.
 * ============================================================ */
(function () {
  'use strict';

  // 서버에 공유하지 않는 개인용 키 (사용자별 "현재 열람 중 프로세스" 등)
  var LOCAL_KEYS = { 'pfbdb:current': true };

  var mem = {};           // key -> string
  var online = false;     // 서버 연결 여부
  var alerted = false;    // 저장 실패 알림 1회 제한
  var queue = Promise.resolve(); // 쓰기 순서 보장

  // ---- 1. 부트 시 스냅샷 동기 로드 ---------------------------------
  try {
    var xhr = new XMLHttpRequest();
    xhr.open('GET', 'api/snapshot', false); // 동기 — 앱 부트 전에 완료 보장
    xhr.send(null);
    if (xhr.status === 200) {
      var snap = JSON.parse(xhr.responseText);
      for (var k in snap) mem[k] = snap[k];
      online = true;
    }
  } catch (e) { /* 서버 미기동 */ }

  if (!online) {
    console.warn('[store.js] 서버(api/snapshot) 연결 실패 — localStorage 폴백 모드. ' +
      '이 상태에서 저장한 내용은 다른 사용자와 공유되지 않습니다. server.py 실행 여부를 확인하세요.');
    try {
      setTimeout(function () {
        alert('⚠ 데이터 서버에 연결하지 못했습니다.\n' +
          '지금 저장하는 내용은 이 브라우저에만 남고 팀과 공유되지 않습니다.\n' +
          '서버에서 server.py 가 실행 중인지 확인해 주세요.');
      }, 500);
    } catch (e) {}
  }

  // ---- 2. 서버 전송 (순서 보장, 실패 시 1회 경고) --------------------
  function send(path, body) {
    queue = queue.then(function () {
      return fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
      }).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
      });
    }).catch(function (e) {
      console.error('[store.js] 서버 저장 실패:', e);
      if (!alerted) {
        alerted = true;
        try { alert('⚠ 서버 저장에 실패했습니다. 네트워크 또는 server.py 상태를 확인하세요.\n(작업 내용은 화면에는 유지되지만 서버에 기록되지 않았을 수 있습니다)'); } catch (x) {}
      }
    });
  }

  // ---- 3. localStorage 호환 API ------------------------------------
  window.PFB = {
    getItem: function (k) {
      if (LOCAL_KEYS[k] || !online) {
        try { return localStorage.getItem(k); } catch (e) { return null; }
      }
      return Object.prototype.hasOwnProperty.call(mem, k) ? mem[k] : null;
    },
    setItem: function (k, v) {
      v = String(v);
      if (LOCAL_KEYS[k] || !online) {
        try { localStorage.setItem(k, v); } catch (e) {}
        if (LOCAL_KEYS[k]) return;
      }
      mem[k] = v;
      if (online) send('api/set', { key: k, value: v });
    },
    removeItem: function (k) {
      if (LOCAL_KEYS[k] || !online) {
        try { localStorage.removeItem(k); } catch (e) {}
        if (LOCAL_KEYS[k]) return;
      }
      delete mem[k];
      if (online) send('api/del', { key: k });
    },
    /* 다른 사용자의 변경을 반영하려면 새로고침(F5) — v1은 실시간 동기화 없음 */
    _online: function () { return online; }
  };
})();
