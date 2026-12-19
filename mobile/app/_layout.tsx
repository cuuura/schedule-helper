import { Stack, useRootNavigationState, useRouter, useSegments } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { useEffect } from 'react';
import { useAutoSync, useReady, useSyncStatus } from '@/data';
import { useNotificationsSetup } from '@/notifications';
import { useTheme } from '@/theme';

/** 아직 연결하지 않았으면(처음 실행, 연결 끊기 뒤) 처음 연결 화면으로 보낸다. 딥링크 pair 경로는 그대로 둔다. */
function usePairGuard() {
  const ready = useReady();
  const { connection } = useSyncStatus();
  const router = useRouter();
  const segments = useSegments();
  const navReady = !!useRootNavigationState()?.key;
  const first = segments[0] as string | undefined;
  useEffect(() => {
    if (!ready || !navReady) return;
    if (connection === 'unpaired' && first !== 'connect' && first !== 'pair') router.replace('/connect');
  }, [ready, navReady, connection, first, router]);
}

export default function RootLayout() {
  const { colors, scheme } = useTheme();
  useAutoSync();
  useNotificationsSetup();
  usePairGuard();
  return (
    <>
      <StatusBar style={scheme === 'dark' ? 'light' : 'dark'} />
      <Stack screenOptions={{ headerShown: false, contentStyle: { backgroundColor: colors.bg } }}>
        <Stack.Screen name="(tabs)" />
        <Stack.Screen name="task/[gid]" />
        <Stack.Screen name="connect" options={{ gestureEnabled: false }} />
        <Stack.Screen name="pair" />
      </Stack>
    </>
  );
}
