import { useRouter } from 'expo-router';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import type { TaskItem } from '@/data';
import { taskSubline } from '@/format';
import { useTheme } from '@/theme';
import { Icon } from './Icon';
import { Badge } from './kit';

/** 오늘 화면의 업무 한 줄: 원을 누르면 완료, 줄을 누르면 상세. */
export function TaskRow({ task, badge, last, onComplete }: { task: TaskItem; badge: 'overdue' | 'today' | null; last: boolean; onComplete: (gid: string) => void }) {
  const { colors } = useTheme();
  const router = useRouter();
  const done = task.completed;
  return (
    <View style={[styles.row, { borderBottomColor: colors.line, borderBottomWidth: last ? 0 : 1 }]}>
      {done ? (
        <View accessibilityLabel="완료됨" style={[styles.circle, { backgroundColor: colors.success_ink, borderWidth: 0 }]}>
          <Icon name="check" size={14} color={colors.bg} strokeWidth={3} />
        </View>
      ) : (
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={`${task.title} 완료로 표시`}
          hitSlop={10}
          onPress={() => onComplete(task.gid)}
          style={[styles.circle, { borderColor: colors.line, borderWidth: 2 }]}
        />
      )}
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={`${task.title} 상세 보기`}
        onPress={() => router.push({ pathname: '/task/[gid]', params: { gid: task.gid } })}
        style={styles.body}
      >
        <Text style={{ fontSize: 15, fontWeight: done ? '400' : '500', color: done ? colors.ink_muted : colors.ink_strong, textDecorationLine: done ? 'line-through' : 'none' }}>{task.title}</Text>
        <Text style={{ fontSize: 12, color: colors.ink_muted }}>{done ? '휴대폰에서 완료 · PC에 반영 대기' : taskSubline(task)}</Text>
      </Pressable>
      {!done && badge === 'today' && <Badge tone="danger">오늘 마감</Badge>}
      {!done && badge === 'overdue' && <Badge tone="danger">기한 지남</Badge>}
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 14, minHeight: 56 },
  circle: { width: 24, height: 24, borderRadius: 12, alignItems: 'center', justifyContent: 'center' },
  body: { flex: 1, minHeight: 44, justifyContent: 'center', paddingVertical: 8 },
});
