import type { ConfigContext, ExpoConfig } from 'expo/config';

// EDITION=standard|chorong 로 빌드마다 앱 이름·패키지·색을 바꾼다. PC의 schedule_helper/edition.py와 같은 두 판이다.
export type Edition = 'standard' | 'chorong';

const EDITIONS: Record<Edition, { name: string; slug: string; pkg: string; scheme: string; splash: string; primary: string }> = {
  standard: {
    name: '업무 비서',
    slug: 'schedulehelper',
    pkg: 'com.cuuura.schedulehelper',
    scheme: 'schedulehelper',
    splash: '#f3f6fa',
    primary: '#2563a6', // theme.ts standard light primary (알림 아이콘 색)
  },
  chorong: {
    name: '업무 비서 초롱',
    slug: 'schedulehelper-chorong',
    pkg: 'com.cuuura.schedulehelper.chorong',
    scheme: 'schedulehelper',
    splash: '#faf5fc',
    primary: '#a8448f', // theme.ts chorong light primary
  },
};

export function resolveEdition(value: string | undefined): Edition {
  return value?.trim().toLowerCase() === 'chorong' ? 'chorong' : 'standard';
}

export default ({ config }: ConfigContext): ExpoConfig => {
  const edition = resolveEdition(process.env.EDITION);
  const e = EDITIONS[edition];
  return {
    ...config,
    name: e.name,
    slug: e.slug,
    version: '0.1.0',
    orientation: 'portrait',
    userInterfaceStyle: 'automatic',
    // PC가 만드는 연결 QR(schedulehelper://pair?...)이 두 판 어느 쪽에서나 열리도록 같은 scheme을 쓴다.
    scheme: [e.scheme],
    icon: './assets/icon.png',
    android: {
      package: e.pkg,
      // CI(.github/workflows/android-apk.yml)가 빌드 번호를 넣는다. 올라가야 휴대폰에서 업데이트로 설치된다.
      versionCode: Math.max(1, Number.parseInt(process.env.VERSION_CODE ?? '1', 10) || 1),
      adaptiveIcon: { foregroundImage: './assets/android-icon-foreground.png', monochromeImage: './assets/android-icon-monochrome.png', backgroundColor: e.splash },
      // POST_NOTIFICATIONS(Android 13+ 런타임), 정확한 알람: 12는 SCHEDULE_EXACT_ALARM, 13+는 USE_EXACT_ALARM(자동 허용), 부팅 후 재예약은 expo-notifications가 RECEIVE_BOOT_COMPLETED로 처리.
      permissions: ['android.permission.POST_NOTIFICATIONS', 'android.permission.SCHEDULE_EXACT_ALARM', 'android.permission.USE_EXACT_ALARM', 'android.permission.RECEIVE_BOOT_COMPLETED'],
      // 개발용 오버레이 권한이 릴리스 APK에 딸려 들어온다. 앱은 다른 앱 위에 그리지 않으므로 뺀다.
      blockedPermissions: ['android.permission.SYSTEM_ALERT_WINDOW'],
    },
    plugins: [
      'expo-router',
      'expo-secure-store',
      'expo-sqlite',
      ['expo-notifications', { icon: './assets/android-icon-monochrome.png', color: e.primary, defaultChannel: 'general' }],
      'expo-background-task',
      ['expo-camera', { cameraPermission: '업무 비서 연결 QR을 읽기 위해 카메라를 사용합니다.', recordAudioAndroid: false }],
      // Android 10+. R8(코드 축소)은 끈다: Expo 58 템플릿은 릴리스에서 켜 두는데, 켜면 WorkManager(expo-background-task)가
      // 리플렉션으로 만드는 WorkDatabase_Impl 생성자가 지워져 앱이 실행 직후 꺼졌다(2026-12-28, Android smoke test로 재현).
      ['expo-build-properties', { android: { minSdkVersion: 29, enableMinifyInReleaseBuilds: false } }],
    ],
    experiments: { typedRoutes: true },
    extra: { edition },
  };
};
