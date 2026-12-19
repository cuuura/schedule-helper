import { buildBundle, appendRejected, acknowledgedThrough } from '../src/data/outbox';
import { parseHlc } from '../src/data/hlc';
import { parseUtc } from '../src/data/models/dates';
import { ALERT, fixture, PHONE_DEVICE, pairedCore, TASK_A } from './helpers';

describe('outbox 묶음', () => {
  it('행동으로 만든 묶음이 phone_write_bundle.json의 앞 두 변경과 같은 모양이다', async () => {
    const { core, storage } = await pairedCore();
    expect(await core.completeTask(TASK_A)).toBe(true);
    expect(await core.snoozeAlert(ALERT, 60)).toBe(1);
    const bundle = buildBundle(PHONE_DEVICE, 'fixture-phone-generation', await storage.listOutbox());
    const expected = fixture('phone_write_bundle.json');

    expect(Object.keys(bundle).sort()).toEqual(Object.keys(expected).sort());
    expect(bundle).toMatchObject({ format: 1, device: expected.device, generation: expected.generation });
    expect(bundle.changes).toHaveLength(2);
    bundle.changes.forEach((change, i) => {
      const want = expected.changes[i];
      expect(Object.keys(change).sort()).toEqual(Object.keys(want).sort());
      expect([change.gid, change.entity, change.op]).toEqual([want.gid, want.entity, want.op]);
      expect(Object.keys(change.fields).sort()).toEqual(Object.keys(want.fields).sort());
      expect(parseHlc(change.hlc).device).toBe(PHONE_DEVICE);
      expect(change.seq).toBe(i + 1);
    });
    // 값: 같은 순간(시계 고정 02:00Z), 미룸은 +60분
    expect(parseUtc(bundle.changes[0].fields['tasks.completed_at'])!.getTime()).toBe(parseUtc(expected.changes[0].fields['tasks.completed_at'])!.getTime());
    expect(parseUtc(bundle.changes[1].fields.snooze_until_utc)!.getTime()).toBe(parseUtc(expected.changes[1].fields.snooze_until_utc)!.getTime());
    expect(bundle.changes[1].fields.state).toBe('snoozed');
    expect(bundle.changes[0].hlc < bundle.changes[1].hlc).toBe(true);
  });

  it('서버가 확인한 번호까지 지우고 버린 변경은 짧은 기록에 남긴다', () => {
    const reply = fixture('phone_write_reply.json');
    const entries = [1, 2, 3, 4, 5].map((seq) => ({ seq, gid: 'g', entity: 'task', fields: {}, hlc: 'h' }));
    expect(acknowledgedThrough(reply, entries)).toBe(5);
    expect(acknowledgedThrough({ ...reply, accepted_through: 99 }, entries)).toBe(5);
    const log = appendRejected([], reply, '2026-12-16T02:00:00.000Z');
    expect(log).toHaveLength(3);
    expect(log[1]).toMatchObject({ field: null, entity: 'task', reason: '휴대폰은 새 업무나 알림을 만들 수 없습니다.' });
    const many = appendRejected(Array.from({ length: 40 }, () => log[0]), reply, 'x');
    expect(many).toHaveLength(30);
  });
});
