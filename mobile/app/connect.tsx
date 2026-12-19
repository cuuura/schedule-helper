import { CameraView, useCameraPermissions } from 'expo-camera';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useRef, useState } from 'react';
import { KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { parsePairingUri, useActions, useAlertPlan, useTodayView, type PairingInput } from '@/data';
import { requestNotificationPermission } from '@/notifications';
import { pairingErrorMessage, validatePairingForm } from '@/pairingForm';
import { useTheme } from '@/theme';
import { Icon } from '@/ui/Icon';
import { Button } from '@/ui/kit';
import { Screen } from '@/ui/Screen';

type Step = 'scan' | 'code' | 'done';

export default function ConnectScreen() {
  const { colors } = useTheme();
  const router = useRouter();
  const params = useLocalSearchParams<{ server?: string; code?: string }>();
  const actions = useActions();
  const plan = useAlertPlan({ after: new Date() });
  const today = useTodayView();

  const hasLink = !!(params.server || params.code);
  const [step, setStep] = useState<Step>(hasLink ? 'code' : 'scan');
  const [server, setServer] = useState(params.server ?? '');
  const [code, setCode] = useState(params.code ?? '');
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [syncWarning, setSyncWarning] = useState<string | null>(null);
  const [viaCode, setViaCode] = useState(false);
  const scanning = useRef(true);

  const check = validatePairingForm(server, code);

  const connect = async (input: PairingInput, fromCode: boolean) => {
    if (!actions || busy) return;
    setBusy(true);
    setError(null);
    try {
      const outcome = await actions.pair(input);
      setViaCode(fromCode);
      setSyncWarning(outcome.ok ? null : (outcome.error ?? '첫 동기화에 실패했습니다.'));
      setStep('done');
    } catch (e) {
      setError(pairingErrorMessage(e));
      scanning.current = true;
    } finally {
      setBusy(false);
    }
  };

  const submit = () => {
    setTried(true);
    if (check.value) void connect(check.value, true);
  };

  const onScanned = ({ data }: { data: string }) => {
    if (!scanning.current) return;
    scanning.current = false;
    const parsed = parsePairingUri(data);
    if (!parsed) {
      setError('연결용 QR이 아닙니다. PC 앱의 휴대폰 연결 화면에 나온 QR을 비춰 주세요.');
      setTimeout(() => (scanning.current = true), 2000);
      return;
    }
    void connect(parsed, false);
  };

  const finish = async (allow: boolean) => {
    if (allow) await requestNotificationPermission();
    router.replace('/(tabs)');
  };

  const taskCount = today.overdue.length + today.today.length + today.upcoming.reduce((n, d) => n + d.tasks.length, 0) + today.undated.length;
  const stepNo = step === 'scan' ? 1 : step === 'code' ? 2 : 3;

  return (
    <Screen>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ padding: 24, paddingBottom: 28, gap: 18 }}>
          <View accessibilityLabel={`3단계 중 ${stepNo}단계`} style={{ flexDirection: 'row', gap: 6 }}>
            {[1, 2, 3].map((n) => (
              <View key={n} style={{ flex: 1, height: 4, borderRadius: 2, backgroundColor: n <= stepNo ? colors.primary : colors.line }} />
            ))}
          </View>

          {step === 'scan' && <ScanStep onScanned={onScanned} error={error} busy={busy} onCode={() => { setError(null); setStep('code'); }} />}

          {step !== 'scan' && (
            <>
              <View style={{ gap: 8 }}>
                <Text accessibilityRole="header" style={{ fontSize: 24, fontWeight: '700', color: colors.ink_strong }}>
                  코드로 연결
                </Text>
                <Text style={{ fontSize: 14, lineHeight: 22.4, color: colors.ink_muted }}>PC의 QR 아래에 적힌 서버 주소와 8자리 코드를 넣어 주세요.</Text>
              </View>
              {(step === 'code' || viaCode) && (
                <>
                  <Field label="서버 주소" error={tried ? check.serverError : undefined}>
                    <TextInput
                      accessibilityLabel="서버 주소"
                      value={server}
                      onChangeText={setServer}
                      editable={step === 'code'}
                      placeholder="https://"
                      placeholderTextColor={colors.ink_muted}
                      autoCapitalize="none"
                      autoCorrect={false}
                      keyboardType="url"
                      style={[styles.input, { borderColor: tried && check.serverError ? colors.danger_line : colors.line, color: colors.ink_strong, backgroundColor: colors.surface }]}
                    />
                  </Field>
                  <Field label="연결 코드" error={tried ? check.codeError : undefined}>
                    <TextInput
                      accessibilityLabel="연결 코드"
                      value={code}
                      onChangeText={setCode}
                      editable={step === 'code'}
                      placeholder="8자리"
                      placeholderTextColor={colors.ink_muted}
                      autoCapitalize="characters"
                      autoCorrect={false}
                      maxLength={12}
                      style={[styles.input, { borderColor: tried && check.codeError ? colors.danger_line : colors.line, color: colors.ink_strong, backgroundColor: colors.surface, letterSpacing: 4, fontWeight: '700' }]}
                    />
                  </Field>
                </>
              )}
              {error && (
                <Text accessibilityRole="alert" style={{ fontSize: 14, color: colors.danger_ink }}>
                  {error}
                </Text>
              )}
              {step === 'code' && (
                <View style={{ gap: 10 }}>
                  <Button kind="primary" height={48} label={busy ? '연결하는 중…' : '연결'} accessibilityLabel="연결" disabled={busy} onPress={submit} />
                  <Button height={48} label="QR로 연결" onPress={() => { setError(null); setStep('scan'); }} />
                </View>
              )}
            </>
          )}

          {step === 'done' && (
            <>
              <View style={[styles.banner, { backgroundColor: syncWarning ? colors.warning_bg : colors.success_bg }]}>
                <Icon name="check" size={16} color={syncWarning ? colors.warning_ink : colors.success_ink} strokeWidth={2.5} />
                <Text accessibilityRole="alert" style={{ flex: 1, fontSize: 14, color: syncWarning ? colors.warning_ink : colors.success_ink }}>
                  {syncWarning ? `연결됨 · 첫 동기화는 아직입니다 (${syncWarning})` : `연결됨 · 업무 ${taskCount}건, 알림 예정 ${plan.length}건을 받았습니다`}
                </Text>
              </View>
              <View style={[styles.permCard, { backgroundColor: colors.surface, borderColor: colors.line }]}>
                <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
                  <View style={[styles.permIcon, { backgroundColor: colors.warning_bg }]}>
                    <Icon name="bell" size={20} color={colors.warning_ink} />
                  </View>
                  <Text accessibilityRole="header" style={{ flex: 1, fontSize: 17, fontWeight: '700', color: colors.ink_strong }}>
                    마감 알림을 받으시겠어요?
                  </Text>
                </View>
                <Text style={{ fontSize: 14, lineHeight: 22.4, color: colors.ink_muted }}>PC에서 정한 알림 시각에 휴대폰도 울립니다. 정확한 시각에 울리도록 '알람 및 리마인더' 권한도 함께 요청합니다.</Text>
                <View style={{ flexDirection: 'row', gap: 8 }}>
                  <Button height={48} label="나중에" onPress={() => void finish(false)} />
                  <Button height={48} flex={2} kind="primary" label="알림 허용" onPress={() => void finish(true)} />
                </View>
              </View>
            </>
          )}
        </ScrollView>
      </KeyboardAvoidingView>
    </Screen>
  );
}

function Field({ label, error, children }: { label: string; error?: string; children: React.ReactNode }) {
  const { colors } = useTheme();
  return (
    <View style={{ gap: 6 }}>
      <Text style={{ fontSize: 13, fontWeight: '500', color: colors.ink }}>{label}</Text>
      {children}
      {error && (
        <Text accessibilityRole="alert" style={{ fontSize: 12, color: colors.danger_ink }}>
          {error}
        </Text>
      )}
    </View>
  );
}

function ScanStep({ onScanned, error, busy, onCode }: { onScanned: (e: { data: string }) => void; error: string | null; busy: boolean; onCode: () => void }) {
  const { colors } = useTheme();
  const [permission, requestPermission] = useCameraPermissions();
  const granted = permission?.granted === true;
  const corner = { position: 'absolute' as const, width: 36, height: 36, borderColor: '#ffffff' };
  return (
    <>
      <View style={{ gap: 8 }}>
        <Text accessibilityRole="header" style={{ fontSize: 24, fontWeight: '700', lineHeight: 32, color: colors.ink_strong }}>
          PC 화면의 QR을 비춰 주세요
        </Text>
        <Text style={{ fontSize: 14, lineHeight: 22.4, color: colors.ink_muted }}>PC 앱에서 설정 › 서버·휴대폰 연결 › 휴대폰 연결을 누르면 QR이 나옵니다. 코드는 10분 동안 한 번만 쓸 수 있습니다.</Text>
      </View>
      <View accessibilityLabel="카메라 미리보기" style={[styles.viewfinder, { backgroundColor: colors.ink_strong }]}>
        {granted && <CameraView style={StyleSheet.absoluteFill} facing="back" barcodeScannerSettings={{ barcodeTypes: ['qr'] }} onBarcodeScanned={busy ? undefined : onScanned} />}
        {!granted && (
          <View style={{ padding: 24, gap: 12, alignItems: 'center' }}>
            <Text style={{ fontSize: 14, lineHeight: 22, color: '#d8e4f1', textAlign: 'center' }}>
              {permission && !permission.canAskAgain ? '카메라 사용이 막혀 있습니다. 휴대폰 설정에서 허용하거나 아래에서 코드로 입력해 주세요.' : 'QR을 읽으려면 카메라 권한이 필요합니다.'}
            </Text>
            {(!permission || permission.canAskAgain) && <Button kind="primary" label="카메라 허용" accessibilityLabel="카메라 권한 허용" flex={0} onPress={() => void requestPermission()} />}
          </View>
        )}
        <View style={{ position: 'absolute', width: 210, height: 210 }} pointerEvents="none">
          <View style={[corner, { top: 0, left: 0, borderTopWidth: 4, borderLeftWidth: 4, borderTopLeftRadius: 10 }]} />
          <View style={[corner, { top: 0, right: 0, borderTopWidth: 4, borderRightWidth: 4, borderTopRightRadius: 10 }]} />
          <View style={[corner, { bottom: 0, left: 0, borderBottomWidth: 4, borderLeftWidth: 4, borderBottomLeftRadius: 10 }]} />
          <View style={[corner, { bottom: 0, right: 0, borderBottomWidth: 4, borderRightWidth: 4, borderBottomRightRadius: 10 }]} />
          <View style={{ position: 'absolute', left: 12, right: 12, top: '50%', height: 2, backgroundColor: colors.focus }} />
        </View>
        <Text style={{ position: 'absolute', bottom: 14, fontSize: 13, color: '#d8e4f1' }}>{busy ? '연결하는 중…' : 'QR을 네모 안에 맞추면 바로 연결됩니다'}</Text>
      </View>
      {error && (
        <Text accessibilityRole="alert" style={{ fontSize: 14, color: colors.danger_ink }}>
          {error}
        </Text>
      )}
      <Pressable accessibilityRole="button" accessibilityLabel="카메라 없이 코드로 입력" onPress={onCode} style={[styles.linkBtn, { borderColor: colors.line, backgroundColor: colors.surface }]}>
        <Text style={{ fontSize: 15, color: colors.ink }}>카메라 없이 코드로 입력</Text>
      </Pressable>
    </>
  );
}

const styles = StyleSheet.create({
  input: { height: 48, borderWidth: 1, borderRadius: 12, paddingHorizontal: 14, fontSize: 16 },
  banner: { flexDirection: 'row', alignItems: 'center', gap: 8, borderRadius: 12, paddingHorizontal: 14, paddingVertical: 12 },
  permCard: { borderWidth: 1, borderRadius: 16, padding: 18, gap: 12 },
  permIcon: { width: 40, height: 40, borderRadius: 12, alignItems: 'center', justifyContent: 'center' },
  viewfinder: { height: 330, borderRadius: 20, overflow: 'hidden', alignItems: 'center', justifyContent: 'center' },
  linkBtn: { height: 48, borderWidth: 1, borderRadius: 12, alignItems: 'center', justifyContent: 'center' },
});
