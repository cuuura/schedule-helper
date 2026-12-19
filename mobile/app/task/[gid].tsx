import { useLocalSearchParams, useRouter } from 'expo-router';
import { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useActions, useAlertPlan, useTaskDetail } from '@/data';
import { dayTime, dueState, shortDate } from '@/format';
import { useTheme } from '@/theme';
import { Icon } from '@/ui/Icon';
import { Badge, Button, Card, EmptyText } from '@/ui/kit';
import { Screen } from '@/ui/Screen';
import { SnoozeSheet } from '@/ui/SnoozeSheet';

export default function TaskScreen() {
  const { gid } = useLocalSearchParams<{ gid: string }>();
  const { colors } = useTheme();
  const router = useRouter();
  const task = useTaskDetail(gid);
  const plan = useAlertPlan({ after: new Date() });
  const actions = useActions();
  const [snoozing, setSnoozing] = useState(false);
  const now = new Date();

  const header = (
    <View style={styles.top}>
      <Pressable accessibilityRole="button" accessibilityLabel="뒤로" onPress={() => router.back()} style={styles.back}>
        <Icon name="back" size={22} color={colors.ink} />
      </Pressable>
      <Text style={{ fontSize: 15, color: colors.ink_muted }}>업무</Text>
    </View>
  );

  if (!task) {
    return (
      <Screen>
        {header}
        <EmptyText>업무를 찾을 수 없습니다. PC에서 지웠거나 아직 받지 못했을 수 있습니다.</EmptyText>
      </Screen>
    );
  }

  const state = dueState(task, now);
  const due = task.dueDate ? `${shortDate(task.dueDate)}${task.dueTime ? ` ${task.dueTime}` : ''}` : null;
  const planned = plan.filter((p) => p.taskGid === task.gid).slice(0, 3);
  const alertParts = [
    task.leadDays ? `마감 ${task.leadDays}일 전부터` : null,
    ...planned.map((p) => `${dayTime(p.at, now)} ${p.kind}`.trim()),
  ].filter((x): x is string => !!x);
  const rows: [string, string][] = [
    ...(due ? ([['마감', due]] as [string, string][]) : []),
    ...(alertParts.length ? ([['알림', alertParts.join(', ')]] as [string, string][]) : []),
    ...(task.completedAt ? ([['완료', '완료됨']] as [string, string][]) : []),
    ...(task.memo ? ([['메모', task.memo]] as [string, string][]) : []),
  ];
  const canSnooze = !task.completed && task.alertGids.length > 0;

  return (
    <Screen>
      {header}
      <ScrollView contentContainerStyle={{ paddingHorizontal: 20, paddingVertical: 8, gap: 14 }}>
        <View style={{ gap: 8 }}>
          <View style={{ flexDirection: 'row', gap: 6, flexWrap: 'wrap' }}>
            {task.completed ? <Badge tone="success">완료</Badge> : state === 'today' ? <Badge tone="danger">오늘 마감</Badge> : state === 'overdue' ? <Badge tone="danger">기한 지남</Badge> : null}
            {!task.completed && task.status === '기다리는 중' && <Badge tone="warning">기다리는 중</Badge>}
            {task.categoryName && <Badge tone="neutral">{task.categoryName}</Badge>}
          </View>
          <Text accessibilityRole="header" style={{ fontSize: 22, fontWeight: '700', lineHeight: 30, color: colors.ink_strong }}>
            {task.title}
          </Text>
        </View>

        {rows.length > 0 && (
          <Card style={{ paddingVertical: 2, paddingHorizontal: 16 }}>
            {rows.map(([label, value], i) => (
              <View key={label} style={[styles.row, { borderBottomColor: colors.line, borderBottomWidth: i === rows.length - 1 ? 0 : 1 }]}>
                <Text style={{ width: 72, fontSize: 13, color: colors.ink_muted }}>{label}</Text>
                <Text style={{ flex: 1, fontSize: 14, lineHeight: label === '메모' ? 22 : undefined, color: colors.ink }}>{value}</Text>
              </View>
            ))}
          </Card>
        )}

        <View style={[styles.note, { backgroundColor: colors.info_bg }]}>
          <View style={{ marginTop: 2 }}>
            <Icon name="info" size={16} color={colors.info_ink} />
          </View>
          <Text style={{ flex: 1, fontSize: 13, lineHeight: 20, color: colors.info_ink }}>내용 고치기와 첨부 파일 열기는 PC에서 합니다. 휴대폰에서는 완료와 알림만 다룹니다.</Text>
        </View>
      </ScrollView>

      <View style={[styles.footer, { backgroundColor: colors.surface, borderTopColor: colors.line }]}>
        <Button label="알림 미루기" disabled={!canSnooze} onPress={() => setSnoozing(true)} />
        <Button
          kind="primary"
          flex={2}
          label={task.completed ? '완료됨' : '완료로 표시'}
          accessibilityLabel={task.completed ? '완료된 업무' : `${task.title} 완료로 표시`}
          disabled={task.completed}
          onPress={() => void actions?.completeTask(task.gid)}
        />
      </View>
      <SnoozeSheet
        title={snoozing ? task.title : null}
        onClose={() => setSnoozing(false)}
        onPick={(minutes) => {
          setSnoozing(false);
          void actions?.snoozeAlert(task.alertGids[0], minutes);
        }}
      />
    </Screen>
  );
}

const styles = StyleSheet.create({
  top: { paddingHorizontal: 8, paddingTop: 8, flexDirection: 'row', alignItems: 'center', gap: 4 },
  back: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
  row: { flexDirection: 'row', gap: 12, paddingVertical: 12 },
  note: { flexDirection: 'row', gap: 8, borderRadius: 12, paddingHorizontal: 14, paddingVertical: 12 },
  footer: { flexDirection: 'row', gap: 8, paddingHorizontal: 20, paddingTop: 12, paddingBottom: 24, borderTopWidth: 1 },
});
