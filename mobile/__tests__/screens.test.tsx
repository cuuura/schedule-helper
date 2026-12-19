import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import ConnectScreen from '../app/connect';
import AlertsScreen from '../app/(tabs)/alerts';
import TodayScreen from '../app/(tabs)/index';
import { validatePairingForm } from '../src/pairingForm';
import { FakeServer, TASK_A, TASK_B } from './helpers';
import { router, state, unpairedCore } from './screenHelpers';

jest.mock('expo-router', () => {
  const { router, state } = require('./screenHelpers');
  return { useRouter: () => router, useLocalSearchParams: () => state.params, Redirect: () => null, useSegments: () => [] };
});
jest.mock('expo-camera', () => ({
  CameraView: () => null,
  useCameraPermissions: () => [{ granted: false, canAskAgain: true }, jest.fn()],
}));
// 실제 알림 모듈(expo-notifications·kv-store)은 화면 시험에서 빼고, 화면이 쓰는 API만 흉내 낸다
jest.mock('@/notifications', () => {
  const { useState } = require('react');
  return {
    useNotifyMode: () => useState('all'),
    requestNotificationPermission: jest.fn(async () => false),
    useNotificationsSetup: () => {},
  };
});
jest.mock('react-native-safe-area-context', () => ({ useSafeAreaInsets: () => ({ top: 0, bottom: 0, left: 0, right: 0 }) }));
jest.mock('../src/data/runtime', () => {
  const { state } = require('./screenHelpers');
  return { getCore: async () => state.core, peekCore: () => state.core };
});

beforeEach(() => {
  jest.clearAllMocks();
  state.params = {};
});

async function pairedToday() {
  const { core, server } = await unpairedCore();
  await core.pair({ server: 'http://pc.local:8080', code: 'ABCD2345' });
  return { core, server };
}

describe('오늘 화면', () => {
  it('받은 자료를 보여 준다: 날짜, 지금 알림, 오늘 할 업무, 다가오는 7일', async () => {
    await pairedToday();
    await render(<TodayScreen />);
    expect(screen.getByText('12월 17일 목요일')).toBeTruthy();
    expect(screen.getByText('지금 알림 1건')).toBeTruthy();
    expect(screen.getByText('오늘 할 업무 1')).toBeTruthy();
    expect(screen.getAllByText('보고서 제출')).toHaveLength(2); // 지금 알림 카드 + 업무 줄
    expect(screen.getByText('오늘 마감')).toBeTruthy();
    expect(screen.getByText('다가오는 7일')).toBeTruthy();
    expect(screen.getByText(/자료 정리/)).toBeTruthy();
    expect(screen.getByText(/PC와 .*맞춤/)).toBeTruthy();
  });

  it('알림 확인 단추가 confirmAlert를 부른다', async () => {
    const { core } = await pairedToday();
    const spy = jest.spyOn(core, 'confirmAlert');
    await render(<TodayScreen />);
    await fireEvent.press(screen.getByRole('button', { name: '보고서 제출 알림 확인' }));
    await waitFor(() => expect(spy).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByText('지금 알림 1건')).toBeNull());
  });

  it('원을 누르면 완료로 바뀌어 줄이 그어진다', async () => {
    const { core } = await pairedToday();
    const spy = jest.spyOn(core, 'completeTask');
    await render(<TodayScreen />);
    await fireEvent.press(screen.getByRole('button', { name: '보고서 제출 완료로 표시' }));
    await waitFor(() => expect(spy).toHaveBeenCalledWith(TASK_A));
    await waitFor(() => expect(screen.getByLabelText('완료됨')).toBeTruthy());
    expect(screen.getByText('오늘 할 업무 0')).toBeTruthy();
  });

  it('업무가 없으면 빈 상태 문구', async () => {
    const server = new FakeServer();
    const { core } = await unpairedCore(server, () => new Date(2026, 11, 1, 9));
    await core.pair({ server: 'http://pc.local:8080', code: 'ABCD2345' });
    await render(<TodayScreen />);
    expect(screen.getByText('오늘 할 업무가 없습니다.')).toBeTruthy();
    expect(screen.getByText('앞으로 7일 안에 마감인 업무가 없습니다.')).toBeTruthy();
  });
});

describe('알림함', () => {
  it('미루기는 선택지를 열고 snoozeAlert에 분을 넘긴다', async () => {
    const { core } = await pairedToday();
    const spy = jest.spyOn(core, 'snoozeAlert');
    await render(<AlertsScreen />);
    expect(screen.getByLabelText('받은 알림 1건')).toBeTruthy();
    await fireEvent.press(screen.getByRole('button', { name: '보고서 제출 알림 미루기' }));
    await fireEvent.press(screen.getByRole('button', { name: '3시간 뒤에 다시 알림' }));
    await waitFor(() => expect(spy).toHaveBeenCalledWith(expect.any(String), 180));
    await fireEvent.press(screen.getByRole('tab', { name: '미룬 알림 1건' }));
    expect(screen.getByText('보고서 제출')).toBeTruthy();
  });
});

describe('처음 연결', () => {
  it('입력 검사: 잘못된 주소·코드는 안내하고 연결하지 않는다', () => {
    expect(validatePairingForm('sh.example.com', 'K7Q2')).toMatchObject({ value: null, serverError: expect.stringContaining('http'), codeError: expect.stringContaining('8자리') });
    expect(validatePairingForm('https://sh.example.com/', 'k7q2 m9xa').value).toEqual({ server: 'https://sh.example.com', code: 'K7Q2M9XA' });
  });

  it('코드 입력 화면: 검증 오류 → 올바른 입력으로 연결 → 알림 권한 카드', async () => {
    const { core } = await unpairedCore();
    const spy = jest.spyOn(core, 'pair');
    await render(<ConnectScreen />);
    await fireEvent.press(screen.getByRole('button', { name: '카메라 없이 코드로 입력' }));
    await fireEvent.press(screen.getByRole('button', { name: '연결' }));
    expect(screen.getByText(/http:\/\/ 또는 https:\/\//)).toBeTruthy();
    expect(screen.getByText('연결 코드는 영문·숫자 8자리입니다.')).toBeTruthy();
    expect(spy).not.toHaveBeenCalled();

    await fireEvent.changeText(screen.getByLabelText('서버 주소'), 'http://pc.local:8080');
    await fireEvent.changeText(screen.getByLabelText('연결 코드'), 'abcd 2345');
    await act(async () => {
      await fireEvent.press(screen.getByRole('button', { name: '연결' }));
    });
    await waitFor(() => expect(screen.getByText(/연결됨 · 업무 \d+건/)).toBeTruthy());
    expect(spy.mock.calls[0][0]).toEqual({ server: 'http://pc.local:8080', code: 'ABCD2345' });
    expect(screen.getByText('마감 알림을 받으시겠어요?')).toBeTruthy();
    await fireEvent.press(screen.getByRole('button', { name: '나중에' }));
    expect(router.replace).toHaveBeenCalledWith('/(tabs)');
  });

  it('딥링크 값으로 미리 채워 연다', async () => {
    await unpairedCore();
    state.params = { server: 'https://sh.example.com', code: 'K7Q2M9XA' };
    await render(<ConnectScreen />);
    expect(screen.getByLabelText('서버 주소').props.value).toBe('https://sh.example.com');
    expect(screen.getByLabelText('연결 코드').props.value).toBe('K7Q2M9XA');
  });
});
