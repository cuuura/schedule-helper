import Constants from 'expo-constants';

export type Edition = 'standard' | 'chorong';

/** app.config.ts의 extra.edition(EDITION 환경변수로 빌드마다 정한다). */
export function currentEdition(): Edition {
  const value = (Constants.expoConfig?.extra as { edition?: string } | undefined)?.edition;
  return value === 'chorong' ? 'chorong' : 'standard';
}
