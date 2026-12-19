import { useLocalSearchParams } from 'expo-router';
import { Text, View } from 'react-native';
import { useTheme } from '@/theme';

// 자리표시 화면: useTaskDetail(gid)로 채운다.
export default function TaskScreen() {
  const { gid } = useLocalSearchParams<{ gid: string }>();
  const { colors } = useTheme();
  return (
    <View style={{ flex: 1, backgroundColor: colors.bg, padding: 16 }}>
      <Text style={{ color: colors.ink }}>업무 {gid}</Text>
    </View>
  );
}
