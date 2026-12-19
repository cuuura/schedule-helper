import { Redirect, useLocalSearchParams } from 'expo-router';

/** 딥링크 `schedulehelper://pair?server=…&code=…`: 처음 연결 화면으로 값을 넘긴다. */
export default function PairLink() {
  const { server, code } = useLocalSearchParams<{ server?: string; code?: string }>();
  return <Redirect href={{ pathname: '/connect', params: { server: server ?? '', code: code ?? '' } }} />;
}
