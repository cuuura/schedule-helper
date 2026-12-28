import fs from 'fs';
import path from 'path';
import appConfig from '../app.config';
import { themeColors } from '../src/theme';

const config = (edition?: string) => {
  const before = process.env.EDITION;
  if (edition === undefined) delete process.env.EDITION;
  else process.env.EDITION = edition;
  try {
    return appConfig({ config: {} as any, projectRoot: '.' } as any) as any;
  } finally {
    if (before === undefined) delete process.env.EDITION;
    else process.env.EDITION = before;
  }
};

describe('판(edition)별 앱 설정', () => {
  it('standard(기본)', () => {
    const c = config();
    expect([c.name, c.android.package, c.extra.edition]).toEqual(['업무 비서', 'com.cuuura.schedulehelper', 'standard']);
    // R8을 켜면 WorkManager 데이터베이스 생성자가 지워져 실행 직후 꺼진다(2026-12-28).
    expect(c.plugins).toContainEqual(['expo-build-properties', { android: { minSdkVersion: 29, enableMinifyInReleaseBuilds: false } }]);
  });
  it('chorong', () => {
    const c = config('Chorong');
    expect([c.name, c.android.package, c.extra.edition]).toEqual(['업무 비서 초롱', 'com.cuuura.schedulehelper.chorong', 'chorong']);
  });
  it('알 수 없는 값은 standard', () => {
    expect(config('whatever').extra.edition).toBe('standard');
  });
});

describe('테마 토큰이 PC theme.py와 같다', () => {
  const py = fs.readFileSync(path.join(__dirname, '..', '..', 'schedule_helper', 'theme.py'), 'utf-8');
  const seeds = py.slice(py.indexOf('_SEEDS = {'), py.indexOf('# The Standard light table'));
  const status = py.slice(py.indexOf('_STATUS = {'), py.indexOf('# Seeds per theme'));

  for (const edition of ['standard', 'chorong'] as const) {
    for (const scheme of ['light', 'dark'] as const) {
      it(`${edition} ${scheme}`, () => {
        const at = seeds.indexOf(`"${edition}": {`);
        const from = seeds.indexOf(`"${scheme}": dict(`, at);
        const body = seeds.slice(from, seeds.indexOf(')', from));
        const colors = themeColors(edition, scheme) as unknown as Record<string, string>;
        const found = [...body.matchAll(/(\w+)="(#[0-9a-f]{6})"/g)];
        expect(found.length).toBeGreaterThanOrEqual(10);
        for (const [, key, value] of found) if (key in colors) expect(colors[key]).toBe(value);
      });
    }
  }
  for (const scheme of ['light', 'dark'] as const) {
    it(`상태색 ${scheme}`, () => {
      const from = status.indexOf(`"${scheme}": {`);
      const body = status.slice(from, status.indexOf('}', from));
      const colors = themeColors('standard', scheme) as unknown as Record<string, string>;
      const found = [...body.matchAll(/"(\w+)": "(#[0-9a-f]{6})"/g)];
      expect(found.length).toBeGreaterThan(10);
      for (const [, key, value] of found) if (key in colors) expect(colors[key]).toBe(value);
      expect(colors.danger_ink).toBeDefined();
    });
  }
});
