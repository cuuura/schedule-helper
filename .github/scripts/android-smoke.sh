#!/usr/bin/env bash
# 에뮬레이터에서 APK를 설치·실행해 20초 뒤에도 프로세스가 살아 있는지 본다. PKG 환경 변수가 패키지 이름.
set -u
apk="$1"
adb install -r "$apk"
adb logcat -c
adb shell monkey -p "$PKG" -c android.intent.category.LAUNCHER 1
sleep 25
adb logcat -d > logcat.txt
pid=$(adb shell pidof "$PKG" | tr -d '\r')
echo "==== crash / JS errors ===="
grep -E -A60 'FATAL EXCEPTION|AndroidRuntime|ReactNativeJS|libc  *: Fatal|DEBUG   :|E unknown:ReactNative|ExpoModulesCore' logcat.txt | head -400
echo "==== app pid: ${pid:-none} ===="
adb exec-out screencap -p > screen.png || true
if [ -z "$pid" ]; then
  echo "::error::$PKG is not running 25s after launch"
  echo "==== full logcat tail ===="; tail -300 logcat.txt
  exit 1
fi
echo "app is alive"
echo "==== on-screen text ===="
adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1 && adb shell cat /sdcard/ui.xml | grep -o 'text="[^"]\+"' | head -40
