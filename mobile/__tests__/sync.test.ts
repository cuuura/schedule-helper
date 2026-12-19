import { Core } from '../src/data/core';
import { META, MemoryStorage } from '../src/data/storage';
import { MemoryTokenStore } from '../src/data/tokens';
import { ALERT, fixture, FakeServer, PHONE_DEVICE, pairedCore, TASK_A, TASK_B, NOW } from './helpers';

describe('연결과 첫 동기화', () => {
  it('코드로 연결하고 snapshot을 받아 업무가 보인다', async () => {
    const { core, server, outcome, storage, tokens } = await pairedCore();
    expect(outcome).toMatchObject({ ok: true, pulled: 4 });
    expect(server.calls[0]).toMatchObject({ method: 'POST', path: '/v1/pairings/claim', body: { code: 'ABCD2345', name: '휴대폰', kind: 'phone' } });
    expect(server.calls[0].headers.Authorization).toBeUndefined();
    expect(server.calls.slice(1).map((c) => c.path)).toEqual(['/v1/snapshot', '/v1/changes?after=4']);
    expect(server.calls[1].headers.Authorization).toBe('Bearer secret-token-123');
    expect(core.connection()).toBe('connected');
    expect(core.taskDetail(TASK_A)?.title).toBe('보고서 제출');
    expect(core.syncStatus()).toMatchObject({ connection: 'connected', error: null, pendingChanges: 0, serverUrl: 'http://pc.local:8080' });
    expect(core.syncStatus().lastSyncUtc).toBe(NOW.toISOString());
    // 토큰은 보안 저장소에만 있고 sqlite(meta·기록)에는 없다
    expect(await tokens.get()).toBe('secret-token-123');
    const dump = JSON.stringify([await storage.loadRecords(), await Promise.all(Object.values(META).map((k) => storage.getMeta(k)))]);
    expect(dump).not.toContain('secret-token-123');
    expect(await storage.getMeta(META.lastServerSeq)).toBe('4');
    expect(await storage.getMeta(META.deviceId)).toBe(PHONE_DEVICE);
  });

  it('앱을 다시 열어도 같은 상태(저장소에서 복원)', async () => {
    const { storage, tokens, server } = await pairedCore();
    const again = await Core.create({ storage, tokens, fetch: server.fetch, autoSync: false });
    expect(again.connection()).toBe('connected');
    expect(again.todayView(new Date(2026, 11, 17, 9)).today).toHaveLength(1);
  });

  it('changes는 more가 true인 동안 이어 받는다', async () => {
    const server = new FakeServer();
    const reply = fixture('changes_reply.json');
    const pages = [
      { bundles: [], server_seq: 10, more: true },
      { bundles: [{ ...reply.bundles[0], changes: [{ ...reply.bundles[0].changes[0], hlc: '1797382900000-0000-' + 'a'.repeat(31) + '1', fields: { 'tasks.title': '바뀐 제목' } }] }], server_seq: 11, more: false },
    ];
    server.handlers['GET /v1/changes'] = () => ({ body: pages.shift() });
    const { core } = await pairedCore(server);
    expect(server.calls.filter((c) => c.path.startsWith('/v1/changes?')).map((c) => c.path)).toEqual(['/v1/changes?after=4', '/v1/changes?after=10']);
    expect(core.taskDetail(TASK_A)?.title).toBe('바뀐 제목');
  });

  it('자기 기기가 만든 묶음은 무시한다', async () => {
    const server = new FakeServer();
    const reply = fixture('changes_reply.json');
    server.handlers['GET /v1/changes'] = () => ({ body: { bundles: [{ ...reply.bundles[0], device: PHONE_DEVICE, changes: [{ ...reply.bundles[0].changes[0], hlc: '1797382999999-0000-' + PHONE_DEVICE, fields: { 'tasks.title': '메아리' } }] }], server_seq: 5, more: false } });
    const { core } = await pairedCore(server);
    expect(core.taskDetail(TASK_A)?.title).toBe('보고서 제출');
  });
});

describe('휴대폰 쓰기와 보내기', () => {
  it('완료: 낙관적으로 바로 반영되고 outbox → POST /v1/changes → 비워진다', async () => {
    const { core, server, storage } = await pairedCore();
    expect(await core.completeTask(TASK_A)).toBe(true);
    expect(core.taskDetail(TASK_A)).toMatchObject({ completed: true, status: '완료' });
    expect(core.syncStatus().pendingChanges).toBe(1);
    expect(await core.completeTask(TASK_A)).toBe(false); // 이미 완료: 변경 없음
    const out = await core.syncNow();
    expect(out).toMatchObject({ ok: true, pushed: 1 });
    const post = server.calls.find((c) => c.method === 'POST' && c.path === '/v1/changes')!;
    expect(post.body).toMatchObject({ format: 1, device: PHONE_DEVICE, generation: 'fixture-phone-generation' });
    expect(post.body.changes).toHaveLength(1);
    expect(Object.keys(post.body.changes[0].fields)).toEqual(['tasks.completed_at']);
    expect(await storage.listOutbox()).toEqual([]);
    expect(core.syncStatus().pendingChanges).toBe(0);
  });

  it('기다리는 중 업무를 완료하면 PC의 close_waiting처럼 보드 행도 되돌린다', async () => {
    const server = new FakeServer();
    const reply = fixture('changes_reply.json');
    reply.bundles[0].changes[0].fields = { ...reply.bundles[0].changes[0].fields, 'task_board.@row': true, 'task_board.state': '기다리는 중', 'task_board.waiting_prior_state': '하는 중', 'task_board.recheck_date': '2026-12-20' };
    server.handlers['GET /v1/snapshot'] = () => ({ body: { bundle: reply.bundles[0], server_seq: 4 } });
    const { core, storage } = await pairedCore(server);
    expect(core.taskDetail(TASK_A)!.status).toBe('기다리는 중');
    await core.completeTask(TASK_A);
    const [entry] = await storage.listOutbox();
    expect(entry.fields).toMatchObject({ 'task_board.state': '하는 중', 'task_board.recheck_date': null, 'task_board.waiting_prior_state': null, 'task_board.waiting_revision': null });
    expect(Object.keys(entry.fields).sort()).toEqual(['task_board.recheck_date', 'task_board.state', 'task_board.waiting_prior_state', 'task_board.waiting_revision', 'tasks.completed_at']);
  });

  it('알림 미루기·확인은 같은 업무의 열린 행을 모두 바꾼다', async () => {
    const { core, storage } = await pairedCore();
    expect(await core.snoozeAlert(ALERT, 30)).toBe(1);
    expect(core.alertsInbox().snoozed).toHaveLength(1);
    expect((await storage.listOutbox())[0].fields).toEqual({ state: 'snoozed', snooze_until_utc: '2026-12-16T02:30:00.0000000Z' });
    expect(await core.confirmAlert(ALERT)).toBe(1);
    expect(core.alertsInbox().done).toHaveLength(1);
    expect(await core.confirmAlert(ALERT)).toBe(0); // 이미 끝난 알림: 변경 없음
    await expect(core.snoozeAlert(ALERT, 0)).rejects.toThrow();
    await expect(core.completeTask('없는-업무')).rejects.toThrow();
    await expect(core.confirmAlert(TASK_A)).rejects.toThrow(); // 업무 gid는 알림이 아니다
  });

  it('push의 rejected 항목은 outbox에서 버리고 기록한다(phone_write_reply)', async () => {
    const server = new FakeServer();
    server.handlers['POST /v1/changes'] = () => ({ body: { ...fixture<any>('phone_write_reply.json'), accepted_through: 1 } });
    const { core } = await pairedCore(server);
    await core.completeTask(TASK_A);
    const out = await core.syncNow();
    expect(out.ok).toBe(true);
    expect(core.syncStatus().pendingChanges).toBe(0);
    expect(core.syncStatus().rejected).toHaveLength(3);
    expect(core.syncStatus().rejected[0]).toMatchObject({ gid: TASK_B, field: 'tasks.title' });
  });

  it('동기화를 겹쳐 불러도 서버 호출은 순서대로 한 번씩', async () => {
    const { core, server } = await pairedCore();
    await core.completeTask(TASK_A);
    const before = server.calls.length;
    const [a, b] = await Promise.all([core.syncNow(), core.syncNow()]);
    expect(a).toBe(b);
    expect(server.calls.slice(before).filter((c) => c.method === 'POST')).toHaveLength(1);
  });
});

describe('오류 처리', () => {
  it('서버에 닿지 않으면 상태에 오류를 적고 outbox를 유지한다', async () => {
    const { core, storage, server } = await pairedCore();
    await core.completeTask(TASK_A);
    server.down = true;
    const out = await core.syncNow();
    expect(out).toMatchObject({ ok: false, error: '서버에 연결할 수 없습니다.' });
    expect(core.syncStatus()).toMatchObject({ connection: 'connected', error: '서버에 연결할 수 없습니다.', pendingChanges: 1 });
    expect(await storage.listOutbox()).toHaveLength(1);
  });

  it('401이면 연결 끊김: 토큰을 지우고 더 요청하지 않으며 자료는 남는다', async () => {
    const { core, server, tokens } = await pairedCore();
    server.handlers['GET /v1/changes'] = () => ({ status: 401, body: { detail: '인증이 필요합니다.' } });
    const out = await core.syncNow();
    expect(out.ok).toBe(false);
    expect(core.connection()).toBe('disconnected');
    expect(await tokens.get()).toBeNull();
    const calls = server.calls.length;
    expect(await core.syncNow()).toMatchObject({ ok: false, skipped: 'disconnected' });
    expect(server.calls.length).toBe(calls);
    expect(core.taskDetail(TASK_A)).not.toBeNull();
  });

  it('연결 전에는 동기화·쓰기가 안전하게 거절된다', async () => {
    const core = await Core.create({ storage: new MemoryStorage(), tokens: new MemoryTokenStore(), autoSync: false });
    expect(core.connection()).toBe('unpaired');
    expect(await core.syncNow()).toMatchObject({ ok: false, skipped: 'unpaired' });
    await expect(core.completeTask(TASK_A)).rejects.toThrow();
  });

  it('연결 끊기: 자료·토큰·meta를 모두 지운다', async () => {
    const { core, storage, tokens } = await pairedCore();
    await core.disconnect();
    expect(core.connection()).toBe('unpaired');
    expect(await tokens.get()).toBeNull();
    expect(await storage.loadRecords()).toEqual([]);
    expect(await storage.getMeta(META.deviceId)).toBeNull();
  });
});

describe('pcLastSeen', () => {
  it('종류가 pc인 기기의 가장 최근 접속 시각', async () => {
    const { core, server } = await pairedCore();
    server.handlers['GET /v1/devices'] = () => ({
      body: { devices: [
        { id: 'a', name: 'PC', kind: 'pc', created_utc: 'x', last_seen_utc: '2026-12-16T01:00:00Z' },
        { id: 'b', name: 'PC2', kind: 'pc', created_utc: 'x', last_seen_utc: '2026-12-16T01:30:00Z' },
        { id: 'c', name: '휴대폰', kind: 'mobile', created_utc: 'x', last_seen_utc: '2026-12-16T02:00:00Z' },
        { id: 'd', name: 'AI', kind: 'mcp', created_utc: 'x', last_seen_utc: null },
      ] },
    });
    expect((await core.pcLastSeen())?.toISOString()).toBe('2026-12-16T01:30:00.000Z');
    server.handlers['GET /v1/devices'] = () => ({ body: { devices: [] } });
    expect(await core.pcLastSeen()).toBeNull();
    server.handlers['GET /v1/devices'] = () => ({ status: 500, body: {} });
    expect(await core.pcLastSeen()).toBeNull();
  });
});
