import type { ReactNode } from 'react';
import { Pressable, StyleSheet, Text, View, type StyleProp, type ViewStyle } from 'react-native';
import { useTheme } from '@/theme';

export type Tone = 'danger' | 'warning' | 'success' | 'info' | 'neutral';

export function Badge({ tone, children }: { tone: Tone; children: ReactNode }) {
  const { colors } = useTheme();
  const map = {
    danger: [colors.danger_bg, colors.danger_ink],
    warning: [colors.warning_bg, colors.warning_ink],
    success: [colors.success_bg, colors.success_ink],
    info: [colors.info_bg, colors.info_ink],
    neutral: [colors.line, colors.ink],
  } as const;
  const [bg, fg] = map[tone];
  return (
    <View style={[styles.badge, { backgroundColor: bg }]}>
      <Text style={{ fontSize: 12, color: fg }}>{children}</Text>
    </View>
  );
}

export function Card({ children, style }: { children: ReactNode; style?: StyleProp<ViewStyle> }) {
  const { colors } = useTheme();
  return <View style={[styles.card, { backgroundColor: colors.surface, borderColor: colors.line }, style]}>{children}</View>;
}

export function Button({
  label,
  onPress,
  kind = 'secondary',
  accessibilityLabel,
  disabled,
  flex = 1,
  height = 44,
}: {
  label: string;
  onPress: () => void;
  kind?: 'primary' | 'secondary' | 'danger';
  accessibilityLabel?: string;
  disabled?: boolean;
  flex?: number;
  height?: number;
}) {
  const { colors } = useTheme();
  const bg = kind === 'primary' ? colors.primary : colors.surface;
  const fg = kind === 'primary' ? colors.primary_ink : kind === 'danger' ? colors.danger_ink : colors.ink;
  const border = kind === 'primary' ? 'transparent' : kind === 'danger' ? colors.danger_line : colors.line;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel ?? label}
      accessibilityState={{ disabled: !!disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [styles.button, { flex, height, backgroundColor: bg, borderColor: border, opacity: disabled ? 0.5 : pressed ? 0.8 : 1 }]}
    >
      <Text style={{ color: fg, fontSize: 14, fontWeight: kind === 'primary' ? '500' : '400' }}>{label}</Text>
    </Pressable>
  );
}

export function SectionTitle({ children }: { children: ReactNode }) {
  const { colors } = useTheme();
  return (
    <Text accessibilityRole="header" style={{ fontSize: 14, fontWeight: '700', color: colors.ink_muted }}>
      {children}
    </Text>
  );
}

export function EmptyText({ children }: { children: ReactNode }) {
  const { colors } = useTheme();
  return <Text style={{ fontSize: 14, color: colors.ink_muted, padding: 16, textAlign: 'center', lineHeight: 22 }}>{children}</Text>;
}

const styles = StyleSheet.create({
  badge: { paddingHorizontal: 8, paddingVertical: 3, borderRadius: 6, alignSelf: 'flex-start' },
  card: { borderWidth: 1, borderRadius: 14, overflow: 'hidden' },
  button: { borderWidth: 1, borderRadius: 10, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 16 },
});
