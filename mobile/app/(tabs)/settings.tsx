import Constants from 'expo-constants';
import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Alert, Pressable, ScrollView, StyleSheet, Switch, Text, View } from 'react-native';
import { parseUtc, useActions, useSyncStatus } from '@/data';
import { agoLabel } from '@/format';
import { useNotifyMode, type NotifyMode } from '@/notifications';
import { useSettings, type ThemeMode } from '@/settings';
import { useTheme } from '@/theme';
import { Button, Card } from '@/ui/kit';
import { Screen } from '@/ui/Screen';

const NOTIFY: { mode: NotifyMode; label: string; hint: string }[] = [
  { mode: 'all', label: '모두 받기', hint: 'PC와 휴대폰 모두 울립니다 (기본)' },
  { mode: 'pc_off', label: 'PC가 꺼져 있을 때만', hint: 'PC가 30분 넘게 연결 안 되면 휴대폰이 울립니다' },
  { mode: 'off', label: '끄기', hint: '휴대폰은 보기만 합니다' },
];
const THEMES: { mode: ThemeMode; label: string }[] = [
  { mode: 'system', label: '휴대폰 따르기' },
  { mode: 'light', label: '밝게' },
  { mode: 'dark', label: '어둡게' },
];

function hostOf(url: string | null): string {
  return url ? url.replace(/^https?:\/\//, '') : '연결 안 됨';
}

export default function SettingsScreen() {
  const { colors, edition } = useTheme();
  const router = useRouter();
  const [notify, setNotify] = useNotifyMode();
  const [{ themeMode, showCompleted }, update] = useSettings();
  const status = useSyncStatus();
  const actions = useActions();
  const [busy, setBusy] = useState(false);

  const last = parseUtc(status.lastSyncUtc);
  const syncLine = [
    last ? `마지막 동기화 ${agoLabel(last, new Date())}` : '아직 동기화하지 않았습니다',
    status.pendingChanges ? `PC에 보낼 변경 ${status.pendingChanges}건` : null,
  ]
    .filter(Boolean)
    .join(' · ');

  const sync = async () => {
    setBusy(true);
    try {
      await actions?.syncNow();
    } finally {
      setBusy(false);
    }
  };

  const confirmDisconnect = () =>
    Alert.alert('연결을 끊을까요?', '이 휴대폰에 받아 둔 업무와 알림이 지워집니다. PC의 자료는 그대로입니다. 다시 연결하려면 새 연결 코드가 필요합니다.', [
      { text: '취소', style: 'cancel' },
      { text: '연결 끊기', style: 'destructive', onPress: () => void actions?.disconnect() },
    ]);

  const version = Constants.expoConfig?.version ?? '0.1.0';

  return (
    <Screen>
      <View style={{ paddingHorizontal: 20, paddingTop: 20, paddingBottom: 8 }}>
        <Text accessibilityRole="header" style={{ fontSize: 22, fontWeight: '700', color: colors.ink_strong }}>
          설정
        </Text>
      </View>
      <ScrollView contentContainerStyle={{ paddingHorizontal: 16, paddingTop: 4, paddingBottom: 24, gap: 10 }}>
        <Heading>휴대폰 알림</Heading>
        <Card style={{ paddingVertical: 4, paddingHorizontal: 16 }}>
          <View accessibilityRole="radiogroup" accessibilityLabel="휴대폰 알림">
            {NOTIFY.map((o) => (
              <Pressable
                key={o.mode}
                accessibilityRole="radio"
                accessibilityState={{ checked: notify === o.mode }}
                accessibilityLabel={`${o.label}. ${o.hint}`}
                onPress={() => setNotify(o.mode)}
                style={styles.radioRow}
              >
                <View style={[styles.radio, { borderColor: notify === o.mode ? colors.primary : colors.ink_muted }]}>{notify === o.mode && <View style={[styles.radioDot, { backgroundColor: colors.primary }]} />}</View>
                <View style={{ flex: 1, gap: 2 }}>
                  <Text style={{ fontSize: 15, color: colors.ink_strong }}>{o.label}</Text>
                  <Text style={{ fontSize: 12, color: colors.ink_muted }}>{o.hint}</Text>
                </View>
              </Pressable>
            ))}
          </View>
        </Card>

        <Heading>화면</Heading>
        <Card style={{ paddingVertical: 4, paddingHorizontal: 16 }}>
          <View style={[styles.row, { borderBottomColor: colors.line, borderBottomWidth: 1, flexDirection: 'column', alignItems: 'stretch', gap: 8 }]}>
            <Text style={{ fontSize: 15, color: colors.ink_strong }}>밝기</Text>
            <View accessibilityRole="radiogroup" accessibilityLabel="밝기" style={{ flexDirection: 'row', gap: 6 }}>
              {THEMES.map((t) => {
                const on = themeMode === t.mode;
                return (
                  <Pressable
                    key={t.mode}
                    accessibilityRole="radio"
                    accessibilityState={{ checked: on }}
                    accessibilityLabel={`밝기 ${t.label}`}
                    onPress={() => update({ themeMode: t.mode })}
                    style={[styles.seg, on ? { backgroundColor: colors.primary, borderColor: colors.primary } : { borderColor: colors.line }]}
                  >
                    <Text style={{ fontSize: 13, color: on ? colors.primary_ink : colors.ink }}>{t.label}</Text>
                  </Pressable>
                );
              })}
            </View>
          </View>
          <View style={styles.row}>
            <View style={{ flex: 1, gap: 2 }}>
              <Text style={{ fontSize: 15, color: colors.ink_strong }}>완료한 업무 보이기</Text>
              <Text style={{ fontSize: 12, color: colors.ink_muted }}>오늘 화면에 줄 그어 표시</Text>
            </View>
            <Switch
              accessibilityLabel="완료한 업무 보이기"
              value={showCompleted}
              onValueChange={(v) => update({ showCompleted: v })}
              trackColor={{ true: colors.primary, false: colors.line }}
              thumbColor="#ffffff"
            />
          </View>
        </Card>

        <Heading>연결</Heading>
        <Card style={{ paddingVertical: 4, paddingHorizontal: 16 }}>
          <View style={{ gap: 2, paddingVertical: 12 }}>
            <Text style={{ fontSize: 15, color: colors.ink_strong }}>{hostOf(status.serverUrl)}</Text>
            <Text style={{ fontSize: 12, color: colors.ink_muted }}>{syncLine}</Text>
            {status.connection === 'disconnected' && <Text style={{ fontSize: 12, color: colors.danger_ink }}>연결이 끊겼습니다. 다시 연결해 주세요.</Text>}
            {status.error && status.connection !== 'disconnected' && <Text style={{ fontSize: 12, color: colors.danger_ink }}>{status.error}</Text>}
            {status.rejected.length > 0 && <Text style={{ fontSize: 12, color: colors.ink_muted }}>서버가 받지 않은 변경 {status.rejected.length}건</Text>}
          </View>
          <View style={{ flexDirection: 'row', gap: 8, paddingBottom: 12 }}>
            {status.connection === 'disconnected' ? (
              <Button label="다시 연결" onPress={() => router.push('/connect')} />
            ) : (
              <Button label={busy || status.syncing ? '동기화하는 중…' : '지금 동기화'} accessibilityLabel="지금 동기화" disabled={busy || status.syncing} onPress={() => void sync()} />
            )}
            <Button kind="danger" label="연결 끊기" onPress={confirmDisconnect} />
          </View>
        </Card>
        <Text style={{ paddingHorizontal: 4, fontSize: 12, color: colors.ink_muted }}>
          업무 비서 휴대폰 {version} · {edition === 'chorong' ? 'Chorong' : 'Standard'}
        </Text>
      </ScrollView>
    </Screen>
  );
}

function Heading({ children }: { children: string }) {
  const { colors } = useTheme();
  return (
    <Text accessibilityRole="header" style={{ fontSize: 13, fontWeight: '700', color: colors.ink_muted, paddingHorizontal: 4, paddingTop: 4 }}>
      {children}
    </Text>
  );
}

const styles = StyleSheet.create({
  radioRow: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 10, minHeight: 44 },
  radio: { width: 20, height: 20, borderRadius: 10, borderWidth: 2, alignItems: 'center', justifyContent: 'center' },
  radioDot: { width: 10, height: 10, borderRadius: 5 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 12, minHeight: 44 },
  seg: { flex: 1, height: 44, borderWidth: 1, borderRadius: 10, alignItems: 'center', justifyContent: 'center' },
});
