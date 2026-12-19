import Svg, { Circle, Path, Rect } from 'react-native-svg';

export type IconName = 'sun' | 'calendar' | 'bell' | 'settings' | 'refresh' | 'check' | 'back' | 'prev' | 'next' | 'info';

const PATHS: Record<IconName, string[]> = {
  sun: ['M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4'],
  calendar: ['M3 10h18M8 3v4M16 3v4'],
  bell: ['M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9', 'M10.3 21a1.9 1.9 0 0 0 3.4 0'],
  settings: ['M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1'],
  refresh: ['M21 12a9 9 0 1 1-3-6.7', 'M21 4v5h-5'],
  check: ['M5 12l5 5L20 7'],
  back: ['M15 6l-6 6 6 6'],
  prev: ['M15 6l-6 6 6 6'],
  next: ['M9 6l6 6-6 6'],
  info: ['M12 11v5M12 8h.01'],
};

/** 24×24 선 아이콘(색은 `color`, 두께는 `strokeWidth`). 장식이므로 접근성 트리에서 뺀다. */
export function Icon({ name, size = 22, color, strokeWidth = 2 }: { name: IconName; size?: number; color: string; strokeWidth?: number }) {
  return (
    <Svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke={color} strokeWidth={strokeWidth} strokeLinecap="round" strokeLinejoin="round" accessibilityElementsHidden importantForAccessibility="no-hide-descendants">
      {name === 'sun' && <Circle cx={12} cy={12} r={4} />}
      {name === 'calendar' && <Rect x={3} y={5} width={18} height={16} rx={2} />}
      {name === 'settings' && <Circle cx={12} cy={12} r={3} />}
      {name === 'info' && <Circle cx={12} cy={12} r={9} />}
      {PATHS[name].map((d) => (
        <Path key={d} d={d} />
      ))}
    </Svg>
  );
}
