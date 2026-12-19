import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import { type TaskItem, useActions, usePcLastSeen, useMonthView, useAlertsInbox, useSyncStatus, useTodayView, parseUtc } from '@/data';
import { dueSentence, longDate, syncedLabel, WEEKDAYS, weekdayOf } from '@/format';
import { useSettings } from '@/settings';
import { useTheme } from '@/theme';
import { Icon } from '@/ui/Icon';
import { Button, Card, EmptyText, SectionTitle } from '@/ui/kit';
import { Screen } from '@/ui/Screen';
import { TaskRow } from '@/ui/TaskRow';

const PC_ON_MINUTES = 30;

export default function TodayScreen() {
  const { colors } = useTheme();
  const view = useTodayView();
  const inbox = useAlertsInbox();
  const status = useSyncStatus();
  const actions = useActions();
  const pcSeen = usePcLastSeen();
  const [{ showCompleted }] = useSettings();
  const [refreshing, setRefreshing] = useState(false);

  const date = view.date || undefined;
  const [y, m] = date ? date.split('-').map(Number) : [new Date().getFullYear(), new Date().getMonth() + 1];
  const month = useMonthView(y, m);
  const doneToday = showCompleted && date ? (month.days.find((d) => d.date === date)?.tasks.filter((t) => t.completed) ?? []) : [];

  const now = new Date();
  const alert = inbox.received[0];
  const alertTask = alert?.taskGid ? [...view.overdue, ...view.today, ...view.upcoming.flatMap((d) => d.tasks)].find((t) => t.gid === alert.taskGid) : undefined;
  const open = [...view.overdue.map((t) => ({ t, badge: 'overdue' as const })), ...view.today.map((t) => ({ t, badge: 'today' as const }))];
  const rows = [...open, ...doneToday.map((t) => ({ t, badge: null }))];

  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await actions?.syncNow();
    } finally {
      setRefreshing(false);
    }
  };

  const last = parseUtc(status.lastSyncUtc);
  let syncText: string;
  let syncColor = colors.ink_muted;
  if (status.connection === 'disconnected') {
    syncText = '연결이 끊겼습니다 · 설정에서 다시 연결하세요';
    syncColor = colors.danger_ink;
  } else if (status.syncing) {
    syncText = '동기화하는 중…';
  } else if (status.error) {
    syncText = `${status.error}${last ? ` · ${syncedLabel(last, now)}` : ''}`;
    syncColor = colors.danger_ink;
  } else if (last) {
    syncText = `PC와 ${syncedLabel(last, now)}`;
  } else {
    syncText = '아직 PC와 맞추지 않았습니다';
  }
  if (!status.error && status.connection === 'connected' && pcSeen instanceof Date) {
    syncText += (now.getTime() - pcSeen.getTime()) / 60000 <= PC_ON_MINUTES ? ' · 업무 PC 켜짐' : ' · 업무 PC 꺼짐';
  }

  return (
    <Screen>
      <ScrollView
        contentContainerStyle={{ paddingBottom: 24 }}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} colors={[colors.primary]} tintColor={colors.primary} />}
      >
        <View style={styles.header}>
          <View style={styles.titleRow}>
            <Text accessibilityRole="header" style={{ fontSize: 24, fontWeight: '700', color: colors.ink_strong, flexShrink: 1 }}>
              {date ? longDate(date) : ' '}
            </Text>
            <View style={[styles.pill, { backgroundColor: colors.today_bg }]}>
              <Text style={{ fontSize: 12, fontWeight: '500', color: colors.today_pill }}>오늘</Text>
            </View>
          </View>
          <View style={styles.syncRow} accessibilityRole="text" accessibilityLabel={syncText}>
            <Icon name="refresh" size={14} color={syncColor} />
            <Text style={{ fontSize: 13, color: syncColor, flexShrink: 1 }}>{syncText}</Text>
          </View>
        </View>

        <View style={styles.main}>
          {alert && (
            <View style={[styles.alert, { backgroundColor: colors.warning_bg }]}>
              <View style={styles.alertHead}>
                <Icon name="bell" size={16} color={colors.warning_ink} />
                <Text style={{ fontSize: 13, fontWeight: '700', color: colors.warning_ink }}>지금 알림 {inbox.received.length}건</Text>
              </View>
              <Text style={{ fontSize: 16, fontWeight: '700', color: colors.ink_strong }}>{alert.title}</Text>
              <Text style={{ fontSize: 13, color: colors.ink_muted }}>{alertTask ? dueSentence(alertTask, now) : [alert.kind, alert.detail].filter(Boolean).join(' · ')}</Text>
              <View style={styles.buttons}>
                <Button kind="primary" label="확인" accessibilityLabel={`${alert.title} 알림 확인`} onPress={() => void actions?.confirmAlert(alert.gids[0])} />
                <Button label="1시간 미루기" accessibilityLabel={`${alert.title} 알림 1시간 미루기`} onPress={() => void actions?.snoozeAlert(alert.gids[0], 60)} />
              </View>
            </View>
          )}

          <View style={styles.section}>
            <SectionTitle>오늘 할 업무 {open.length}</SectionTitle>
            <Card>
              {rows.length === 0 ? (
                <EmptyText>오늘 할 업무가 없습니다.</EmptyText>
              ) : (
                rows.map(({ t, badge }, i) => <TaskRow key={t.gid} task={t} badge={badge} last={i === rows.length - 1} onComplete={(gid) => void actions?.completeTask(gid)} />)
              )}
            </Card>
          </View>

          <View style={styles.section}>
            <SectionTitle>다가오는 7일</SectionTitle>
            <Card>
              {view.upcoming.length === 0 ? (
                <EmptyText>앞으로 7일 안에 마감인 업무가 없습니다.</EmptyText>
              ) : (
                view.upcoming.flatMap((d) => d.tasks.map((t) => ({ d: d.date, t }))).map(({ d, t }, i, all) => (
                  <UpcomingRow key={t.gid} date={d} task={t} last={i === all.length - 1} />
                ))
              )}
            </Card>
          </View>
        </View>
      </ScrollView>
    </Screen>
  );
}

function UpcomingRow({ date, task, last }: { date: string; task: TaskItem; last: boolean }) {
  const { colors } = useTheme();
  const router = useRouter();
  const [, , d] = date.split('-').map(Number);
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`${task.title}, ${WEEKDAYS[weekdayOf(date)]}요일 ${d}일 마감, 상세 보기`}
      onPress={() => router.push({ pathname: '/task/[gid]', params: { gid: task.gid } })}
      style={[styles.upRow, { borderBottomColor: colors.line, borderBottomWidth: last ? 0 : 1 }]}
    >
      <Text style={{ width: 44, fontSize: 12, color: colors.ink_muted }}>
        {WEEKDAYS[weekdayOf(date)]} {d}
      </Text>
      <Text style={{ flex: 1, fontSize: 14, color: colors.ink }}>{task.categoryName ? `${task.title} · ${task.categoryName}` : task.title}</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  header: { paddingHorizontal: 20, paddingTop: 20, paddingBottom: 12, gap: 6 },
  titleRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  pill: { paddingHorizontal: 10, paddingVertical: 4, borderRadius: 999 },
  syncRow: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  main: { paddingHorizontal: 16, gap: 14 },
  alert: { borderRadius: 14, paddingHorizontal: 16, paddingVertical: 14, gap: 10 },
  alertHead: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  buttons: { flexDirection: 'row', gap: 8 },
  section: { gap: 8 },
  upRow: { flexDirection: 'row', gap: 12, paddingHorizontal: 14, paddingVertical: 12, minHeight: 44 },
});
