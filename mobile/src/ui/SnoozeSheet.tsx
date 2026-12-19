import { Modal, Pressable, StyleSheet, Text, View } from 'react-native';
import { snoozeChoices } from '@/snooze';
import { useTheme } from '@/theme';

/** 미루기 선택지를 보여 주는 작은 아래쪽 시트. `title`이 null이면 닫힌 상태. */
export function SnoozeSheet({ title, onPick, onClose }: { title: string | null; onPick: (minutes: number) => void; onClose: () => void }) {
  const { colors } = useTheme();
  return (
    <Modal visible={title !== null} transparent animationType="fade" onRequestClose={onClose}>
      <Pressable accessibilityLabel="닫기" accessibilityRole="button" style={styles.scrim} onPress={onClose}>
        <View accessibilityViewIsModal style={[styles.sheet, { backgroundColor: colors.surface, borderColor: colors.line }]}>
          <Text accessibilityRole="header" style={{ fontSize: 16, fontWeight: '700', color: colors.ink_strong }}>
            언제 다시 알릴까요?
          </Text>
          <Text numberOfLines={1} style={{ fontSize: 13, color: colors.ink_muted }}>
            {title}
          </Text>
          {snoozeChoices(new Date()).map((c) => (
            <Pressable
              key={c.key}
              accessibilityRole="button"
              accessibilityLabel={`${c.label} 뒤에 다시 알림`}
              onPress={() => onPick(c.minutes)}
              style={[styles.choice, { borderColor: colors.line }]}
            >
              <Text style={{ fontSize: 15, color: colors.ink_strong }}>{c.label}</Text>
            </Pressable>
          ))}
          <Pressable accessibilityRole="button" accessibilityLabel="취소" onPress={onClose} style={[styles.choice, { borderWidth: 0 }]}>
            <Text style={{ fontSize: 15, color: colors.ink_muted }}>취소</Text>
          </Pressable>
        </View>
      </Pressable>
    </Modal>
  );
}

const styles = StyleSheet.create({
  scrim: { flex: 1, backgroundColor: 'rgba(0,0,0,0.4)', justifyContent: 'flex-end' },
  sheet: { borderTopLeftRadius: 20, borderTopRightRadius: 20, borderWidth: 1, padding: 20, gap: 8, paddingBottom: 28 },
  choice: { height: 48, borderWidth: 1, borderRadius: 12, alignItems: 'center', justifyContent: 'center' },
});
