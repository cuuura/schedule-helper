import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useActions, useAlertsInbox, type AlertLine } from '@/data';
import { dayTime } from '@/format';
import { useTheme } from '@/theme';
import { Badge, Button, Card, EmptyText, type Tone } from '@/ui/kit';
import { Screen } from '@/ui/Screen';
import { SnoozeSheet } from '@/ui/SnoozeSheet';

type Tab = 'received' | 'snoozed' | 'done';
const LABELS: Record<Tab, string> = { received: '받은 알림', snoozed: '미룬 알림', done: '확인함' };
const EMPTY: Record<Tab, string> = {
  received: '새로 받은 알림이 없습니다.',
  snoozed: '미뤄 둔 알림이 없습니다.',
  done: '확인한 알림이 없습니다.',
};

export default function AlertsScreen() {
  const { colors } = useTheme();
  const inbox = useAlertsInbox();
  const actions = useActions();
  const router = useRouter();
  const [tab, setTab] = useState<Tab>('received');
  const [snoozing, setSnoozing] = useState<AlertLine | null>(null);
  const now = new Date();
  const lines = inbox[tab];

  return (
    <Screen>
      <View style={styles.header}>
        <Text accessibilityRole="header" style={{ fontSize: 22, fontWeight: '700', color: colors.ink_strong }}>
          알림함
        </Text>
        <View accessibilityRole="tablist" style={{ flexDirection: 'row', gap: 8 }}>
          {(Object.keys(LABELS) as Tab[]).map((t) => {
            const active = t === tab;
            const count = inbox[t].length;
            return (
              <Pressable
                key={t}
                accessibilityRole="tab"
                accessibilityState={{ selected: active }}
                accessibilityLabel={`${LABELS[t]}${count ? ` ${count}건` : ''}`}
                onPress={() => setTab(t)}
                style={[styles.tab, active ? { backgroundColor: colors.ink_strong } : { backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.line }]}
              >
                <Text style={{ fontSize: 13, color: active ? colors.bg : colors.ink }}>
                  {LABELS[t]}
                  {count ? ` ${count}` : ''}
                </Text>
              </Pressable>
            );
          })}
        </View>
      </View>
      <ScrollView contentContainerStyle={{ paddingHorizontal: 16, paddingTop: 4, paddingBottom: 24, gap: 10 }}>
        {lines.length === 0 ? (
          <Card>
            <EmptyText>{EMPTY[tab]}</EmptyText>
          </Card>
        ) : (
          lines.map((line) => (
            <AlertCard
              key={line.gids[0]}
              line={line}
              now={now}
              onOpen={line.taskGid ? () => router.push({ pathname: '/task/[gid]', params: { gid: line.taskGid! } }) : undefined}
              onConfirm={() => void actions?.confirmAlert(line.gids[0])}
              onSnooze={() => setSnoozing(line)}
            />
          ))
        )}
        <Text style={{ marginHorizontal: 2, marginTop: 4, fontSize: 12, lineHeight: 19.2, color: colors.ink_muted }}>
          확인·미루기는 PC 알림함에도 그대로 반영됩니다. 같은 알림을 PC에서 먼저 확인하면 여기서도 사라집니다.
        </Text>
      </ScrollView>
      <SnoozeSheet
        title={snoozing?.title ?? null}
        onClose={() => setSnoozing(null)}
        onPick={(minutes) => {
          const line = snoozing;
          setSnoozing(null);
          if (line) void actions?.snoozeAlert(line.gids[0], minutes);
        }}
      />
    </Screen>
  );
}

function AlertCard({ line, now, onOpen, onConfirm, onSnooze }: { line: AlertLine; now: Date; onOpen?: () => void; onConfirm: () => void; onSnooze: () => void }) {
  const { colors } = useTheme();
  const done = line.section === 'done';
  const snoozed = line.section === 'snoozed';
  const tone: Tone = done ? 'success' : snoozed ? 'info' : line.source === 'missed' ? 'danger' : 'warning';
  const badge = done ? '확인함' : snoozed ? '미룸' : line.kind || '알림';
  const when = snoozed && line.snoozeUntil ? `${dayTime(line.snoozeUntil, now)}에 다시 알림` : line.at ? dayTime(line.at, now) : '';
  const meta = [when, !snoozed && !done ? line.detail : ''].filter(Boolean).join(' · ');
  return (
    <View style={[styles.card, { backgroundColor: colors.surface, borderColor: colors.line, opacity: done ? 0.75 : 1 }]}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
        <Badge tone={tone}>{badge}</Badge>
        <Text style={{ fontSize: 12, color: colors.ink_muted, flexShrink: 1 }}>{meta}</Text>
      </View>
      <Pressable accessibilityRole="button" accessibilityLabel={`${line.title} 업무 보기`} disabled={!onOpen} onPress={onOpen} style={{ minHeight: 24 }}>
        <Text style={{ fontSize: 15, fontWeight: '500', color: colors.ink_strong }}>
          {line.title}
          {line.count > 1 ? ` (${line.count}건)` : ''}
        </Text>
      </Pressable>
      {!done && (
        <View style={{ flexDirection: 'row', gap: 8 }}>
          <Button kind="primary" label="확인" accessibilityLabel={`${line.title} 알림 확인`} onPress={onConfirm} />
          <Button label="미루기" accessibilityLabel={`${line.title} 알림 미루기`} onPress={onSnooze} />
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  header: { paddingHorizontal: 20, paddingTop: 20, paddingBottom: 8, gap: 12 },
  tab: { height: 44, paddingHorizontal: 14, borderRadius: 999, alignItems: 'center', justifyContent: 'center' },
  card: { borderWidth: 1, borderRadius: 14, padding: 14, gap: 8 },
});
