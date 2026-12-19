import { Tabs } from 'expo-router';
import { Icon, type IconName } from '@/ui/Icon';
import { useTheme } from '@/theme';

const TABS: { name: string; title: string; icon: IconName }[] = [
  { name: 'index', title: '오늘', icon: 'sun' },
  { name: 'calendar', title: '달력', icon: 'calendar' },
  { name: 'alerts', title: '알림함', icon: 'bell' },
  { name: 'settings', title: '설정', icon: 'settings' },
];

export default function TabsLayout() {
  const { colors } = useTheme();
  return (
    <Tabs
      screenOptions={{
        headerShown: false,
        sceneStyle: { backgroundColor: colors.bg },
        tabBarStyle: { backgroundColor: colors.surface, borderTopColor: colors.line, height: 68, paddingTop: 6, paddingBottom: 8 },
        tabBarItemStyle: { minHeight: 56 },
        tabBarLabelStyle: { fontSize: 12 },
        tabBarActiveTintColor: colors.primary,
        tabBarInactiveTintColor: colors.ink_muted,
      }}
    >
      {TABS.map((t) => (
        <Tabs.Screen
          key={t.name}
          name={t.name}
          options={{
            title: t.title,
            tabBarAccessibilityLabel: `${t.title} 탭`,
            tabBarIcon: ({ color }) => <Icon name={t.icon} size={22} color={String(color)} />,
          }}
        />
      ))}
    </Tabs>
  );
}
