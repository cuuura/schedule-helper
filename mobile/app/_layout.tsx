import { Stack } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { useAutoSync } from '@/data';
import { useNotificationsSetup } from '@/notifications';
import { useTheme } from '@/theme';

export default function RootLayout() {
  const { colors, scheme } = useTheme();
  useAutoSync();
  useNotificationsSetup();
  return (
    <>
      <StatusBar style={scheme === 'dark' ? 'light' : 'dark'} />
      <Stack
        screenOptions={{
          headerStyle: { backgroundColor: colors.surface },
          headerTintColor: colors.ink_strong,
          contentStyle: { backgroundColor: colors.bg },
        }}
      >
        <Stack.Screen name="(tabs)" options={{ headerShown: false }} />
        <Stack.Screen name="task/[gid]" options={{ title: '업무' }} />
        <Stack.Screen name="connect" options={{ title: '서버 연결', presentation: 'modal' }} />
      </Stack>
    </>
  );
}
