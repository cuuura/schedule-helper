/**
 * 색 토큰. PC의 schedule_helper/theme.py에서 옮겼다(standard·chorong 시드 + 상태색, 밝게·어둡게).
 * 화면은 16진수 색을 직접 쓰지 말고 `useTheme().colors.<토큰>`만 쓴다.
 */
import { useColorScheme } from 'react-native';
import { currentEdition, type Edition } from './edition';
import { useSettings } from './settings';

export type Scheme = 'light' | 'dark';

export interface ThemeColors {
  bg: string;
  surface: string;
  ink: string;
  ink_strong: string;
  ink_muted: string;
  line: string;
  primary: string;
  /** primary 위에 올리는 글자색. */
  primary_ink: string;
  accent: string;
  focus: string;
  today_bg: string;
  today_pill: string;
  danger_bg: string;
  danger_ink: string;
  danger_line: string;
  warning_bg: string;
  warning_ink: string;
  warning_line: string;
  success_bg: string;
  success_ink: string;
  success_line: string;
  info_bg: string;
  info_ink: string;
  info_line: string;
}

type Seed = Pick<ThemeColors, 'bg' | 'surface' | 'ink' | 'ink_strong' | 'ink_muted' | 'line' | 'primary' | 'accent' | 'focus' | 'today_bg' | 'today_pill'>;

const SEEDS: Record<Edition, Record<Scheme, Seed>> = {
  standard: {
    light: { bg: '#f3f6fa', surface: '#ffffff', ink: '#20334c', ink_strong: '#172b43', ink_muted: '#54667b', line: '#d0dae5', primary: '#2563a6', accent: '#245c97', focus: '#3d78b6', today_bg: '#e8f4ee', today_pill: '#1f6b4a' },
    dark: { bg: '#121a24', surface: '#1a2533', ink: '#e3eaf3', ink_strong: '#f2f6fa', ink_muted: '#9aabbf', line: '#2c3a4c', primary: '#336fb0', accent: '#336fb0', focus: '#6fa8e8', today_bg: '#17352a', today_pill: '#267550' },
  },
  chorong: {
    light: { bg: '#faf5fc', surface: '#ffffff', ink: '#3b2453', ink_strong: '#3b2453', ink_muted: '#7a5a93', line: '#e6d3ec', primary: '#a8448f', accent: '#8a4fc8', focus: '#8a4fc8', today_bg: '#fdeef6', today_pill: '#a8448f' },
    dark: { bg: '#1a1222', surface: '#231830', ink: '#f1e6f6', ink_strong: '#fbf3ff', ink_muted: '#b9a2c9', line: '#3a2a48', primary: '#b14e98', accent: '#8a4fc8', focus: '#d9a6ff', today_bg: '#3a1d33', today_pill: '#a8448f' },
  },
};

// 상태색은 두 판 모두 같다(늦음=빨강, 임박=주황, 완료=초록, 대기·정보=파랑).
const STATUS: Record<Scheme, Omit<ThemeColors, keyof Seed | 'primary_ink'>> = {
  light: {
    danger_bg: '#fbe3e1', danger_ink: '#962e28', danger_line: '#b42318',
    warning_bg: '#fff6e5', warning_ink: '#794710', warning_line: '#d08a00',
    success_bg: '#e3f3ea', success_ink: '#175a30', success_line: '#1b6248',
    info_bg: '#e8eff7', info_ink: '#254769', info_line: '#3d78b6',
  },
  dark: {
    danger_bg: '#3a1c1f', danger_ink: '#ff9e9e', danger_line: '#e05555',
    warning_bg: '#3a2c12', warning_ink: '#ffcd7a', warning_line: '#e0a030',
    success_bg: '#16301f', success_ink: '#8fdcaa', success_line: '#3fa068',
    info_bg: '#1b2c40', info_ink: '#9cc6f2', info_line: '#5b9ad8',
  },
};

export function themeColors(edition: Edition, scheme: Scheme): ThemeColors {
  return { ...SEEDS[edition][scheme], primary_ink: '#ffffff', ...STATUS[scheme] };
}

export interface Theme {
  edition: Edition;
  scheme: Scheme;
  colors: ThemeColors;
}

/** 설정의 밝기(휴대폰 따르기/밝게/어둡게)와 빌드 판(Standard·Chorong)을 따른다. */
export function useTheme(): Theme {
  const system = useColorScheme();
  const [{ themeMode }] = useSettings();
  const scheme: Scheme = themeMode === 'system' ? (system === 'dark' ? 'dark' : 'light') : themeMode;
  const edition = currentEdition();
  return { edition, scheme, colors: themeColors(edition, scheme) };
}
