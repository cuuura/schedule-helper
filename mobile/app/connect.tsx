import { Text, View } from 'react-native';
import { useTheme } from '@/theme';

// 자리표시 화면: 화면 담당 에이전트가 src/data 훅(useTodayView 등)으로 채운다.
export default function ConnectScreen() {
  const { colors } = useTheme();
  return (
    <View style={{ flex: 1, backgroundColor: colors.bg, padding: 16 }}>
      <Text style={{ color: colors.ink }}>서버 연결</Text>
    </View>
  );
}
