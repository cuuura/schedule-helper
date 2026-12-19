import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { localDate, useMonthView, type TaskItem } from '@/data';
import { isHoliday, WEEKDAYS, weekdayOf } from '@/format';
import { useTheme } from '@/theme';
import { Icon } from '@/ui/Icon';
import { Card, EmptyText } from '@/ui/kit';
import { Screen } from '@/ui/Screen';

const pad = (n: number) => String(n).padStart(2, '0');

export default function CalendarScreen() {
  const { colors } = useTheme();
  const router = useRouter();
  const today = localDate(new Date());
  const [ty, tm] = today.split('-').map(Number);
  const [ym, setYm] = useState({ y: ty, m: tm });
  const [selected, setSelected] = useState(today);
  const view = useMonthView(ym.y, ym.m);

  const move = (delta: number) => {
    const idx = ym.y * 12 + (ym.m - 1) + delta;
    const y = Math.floor(idx / 12);
    const m = (idx % 12) + 1;
    setYm({ y, m });
    setSelected(y === ty && m === tm ? today : `${y}-${pad(m)}-01`);
  };

  const dayColor = (date: string, w: number) => (w === 0 || isHoliday(date) ? colors.danger_ink : w === 6 ? colors.info_ink : colors.ink);
  const selectedDay = view.days.find((d) => d.date === selected);
  const [, , sd] = selected.split('-').map(Number);

  const cells: (null | (typeof view.days)[number])[] = [...Array(view.firstWeekday).fill(null), ...view.days];

  return (
    <Screen>
      <View style={styles.header}>
        <Text accessibilityRole="header" style={{ fontSize: 22, fontWeight: '700', color: colors.ink_strong }}>
          {ym.y}년 {ym.m}월
        </Text>
        <View style={{ flexDirection: 'row', gap: 4 }}>
          <Pressable accessibilityRole="button" accessibilityLabel="이전 달" onPress={() => move(-1)} style={styles.navBtn}>
            <Icon name="prev" size={20} color={colors.ink_muted} />
          </Pressable>
          <Pressable accessibilityRole="button" accessibilityLabel="다음 달" onPress={() => move(1)} style={styles.navBtn}>
            <Icon name="next" size={20} color={colors.ink_muted} />
          </Pressable>
        </View>
      </View>
      <ScrollView contentContainerStyle={{ paddingHorizontal: 12, paddingBottom: 24, gap: 12 }}>
        <Card style={{ paddingVertical: 10, paddingHorizontal: 6 }}>
          <View style={styles.week}>
            {WEEKDAYS.map((w, i) => (
              <Text key={w} style={{ flex: 1, textAlign: 'center', fontSize: 12, color: i === 0 ? colors.danger_ink : i === 6 ? colors.info_ink : colors.ink_muted }}>
                {w}
              </Text>
            ))}
          </View>
          <View style={styles.grid}>
            {cells.map((day, i) => {
              if (!day) return <View key={`e${i}`} style={styles.cell} />;
              const dn = Number(day.date.slice(8, 10));
              const isSel = day.date === selected;
              const isToday = day.date === today;
              const dot = day.tasks.length === 0 ? null : day.open > 0 ? colors.primary : colors.success_line;
              return (
                <Pressable
                  key={day.date}
                  accessibilityRole="button"
                  accessibilityLabel={`${ym.m}월 ${dn}일${day.tasks.length ? `, 업무 ${day.tasks.length}건` : ''}${isToday ? ', 오늘' : ''}`}
                  accessibilityState={{ selected: isSel }}
                  onPress={() => setSelected(day.date)}
                  style={styles.cell}
                >
                  <View style={[styles.num, isSel ? { backgroundColor: colors.primary } : isToday ? { backgroundColor: colors.today_bg, borderWidth: 1, borderColor: colors.today_pill } : null]}>
                    <Text style={{ fontSize: 14, color: isSel ? colors.primary_ink : dayColor(day.date, weekdayOf(day.date)), fontWeight: isToday ? '700' : '400' }}>{dn}</Text>
                  </View>
                  <View style={[styles.dot, dot ? { backgroundColor: dot } : null]} />
                </Pressable>
              );
            })}
          </View>
        </Card>

        <View style={{ gap: 8, paddingHorizontal: 4 }}>
          <Text accessibilityRole="header" style={{ fontSize: 14, fontWeight: '700', color: colors.ink_muted }}>
            {sd}일 {WEEKDAYS[weekdayOf(selected)]}요일 · {selectedDay?.tasks.length ?? 0}건
          </Text>
          {!selectedDay || selectedDay.tasks.length === 0 ? (
            <Card>
              <EmptyText>이 날은 마감인 업무가 없습니다.</EmptyText>
            </Card>
          ) : (
            selectedDay.tasks.map((t) => (
              <DayTask key={t.gid} task={t} onOpen={() => router.push({ pathname: '/task/[gid]', params: { gid: t.gid } })} />
            ))
          )}
        </View>
      </ScrollView>
    </Screen>
  );
}

function DayTask({ task, onOpen }: { task: TaskItem; onOpen: () => void }) {
  const { colors } = useTheme();
  const bar = task.completed ? colors.success_line : task.priority >= 2 ? colors.danger_line : colors.primary;
  const sub = [task.dueTime ? `${task.dueTime} 마감` : '시간 없음', task.categoryName, task.completed ? '완료' : null].filter(Boolean).join(' · ');
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`${task.title}, ${sub}, 상세 보기`}
      onPress={onOpen}
      style={[styles.dayTask, { backgroundColor: colors.surface, borderColor: colors.line }]}
    >
      <View style={{ width: 4, alignSelf: 'stretch', borderRadius: 2, backgroundColor: bar }} />
      <View style={{ flex: 1 }}>
        <Text style={{ fontSize: 15, fontWeight: '500', color: task.completed ? colors.ink_muted : colors.ink_strong, textDecorationLine: task.completed ? 'line-through' : 'none' }}>{task.title}</Text>
        <Text style={{ fontSize: 12, color: colors.ink_muted }}>{sub}</Text>
      </View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  header: { paddingHorizontal: 20, paddingTop: 20, paddingBottom: 8, flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  navBtn: { width: 44, height: 44, borderRadius: 10, alignItems: 'center', justifyContent: 'center' },
  week: { flexDirection: 'row', paddingBottom: 6 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', rowGap: 2 },
  cell: { width: `${100 / 7}%`, height: 48, alignItems: 'center', gap: 3 },
  num: { width: 32, height: 32, borderRadius: 16, alignItems: 'center', justifyContent: 'center' },
  dot: { width: 5, height: 5, borderRadius: 3 },
  dayTask: { flexDirection: 'row', gap: 12, alignItems: 'center', borderWidth: 1, borderRadius: 12, paddingHorizontal: 14, paddingVertical: 12, minHeight: 44 },
});
