import type { ConfigContext, ExpoConfig } from 'expo/config';

// EDITION=standard|chorong 로 빌드마다 앱 이름·패키지·색을 바꾼다. PC의 schedule_helper/edition.py와 같은 두 판이다.
export type Edition = 'standard' | 'chorong';

const EDITIONS: Record<Edition, { name: string; slug: string; pkg: string; scheme: string; splash: string }> = {
  standard: {
    name: '업무 비서',
    slug: 'schedulehelper',
    pkg: 'com.cuuura.schedulehelper',
    scheme: 'schedulehelper',
    splash: '#f3f6fa',
  },
  chorong: {
    name: '업무 비서 초롱',
    slug: 'schedulehelper-chorong',
    pkg: 'com.cuuura.schedulehelper.chorong',
    scheme: 'schedulehelper',
    splash: '#faf5fc',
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
      versionCode: 1,
      adaptiveIcon: { foregroundImage: './assets/android-icon-foreground.png', monochromeImage: './assets/android-icon-monochrome.png', backgroundColor: e.splash },
      permissions: [],
    },
    plugins: [
      'expo-router',
      'expo-secure-store',
      'expo-sqlite',
      ['expo-camera', { cameraPermission: '업무 비서 연결 QR을 읽기 위해 카메라를 사용합니다.', recordAudioAndroid: false }],
      ['expo-build-properties', { android: { minSdkVersion: 29 } }], // Android 10+
    ],
    experiments: { typedRoutes: true },
    extra: { edition },
  };
};
