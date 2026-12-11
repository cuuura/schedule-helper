"""Korean.isl must cover every Inno Setup 6 Default.isl message (DI-13, OP-17)."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ISL = ROOT / "windows_python" / "Korean.isl"

# Names Inno Setup 6 reported as "has not been defined for the korean language" (CI run 47893153359).
WARNED_NAMES = (
        "AbortRetryIgnoreCancel", "AbortRetryIgnoreSelectAction", "AbortRetryIgnoreIgnore", "AbortRetryIgnoreRetry",
        "AboutSetupMenuItem", "AboutSetupMessage", "AboutSetupNote", "AboutSetupTitle", "AdminPrivilegesRequired",
        "ApplicationsFound", "ApplicationsFound2", "ArchiveIncorrectPassword", "ArchiveIsCorrupted",
        "ArchiveUnsupportedFormat", "BadDirName32", "BadGroupName", "BeveledLabel", "BrowseDialogLabel",
        "BrowseDialogTitle", "ButtonNewFolder", "ButtonStopDownload", "ButtonStopExtraction", "ButtonWizardBrowse",
        "CannotContinue", "CannotInstallToNetworkDrive", "CannotInstallToUNCPath", "ChangeDiskTitle", "ClickNext",
        "CloseApplications", "CompactInstallation", "ComponentSize1", "ComponentSize2", "ComponentsDiskSpaceGBLabel",
        "ComponentsDiskSpaceMBLabel", "ConfirmDeleteSharedFile2", "ConfirmDeleteSharedFileTitle",
        "CustomInstallation", "DirDoesntExist", "DirDoesntExistTitle", "DirExists", "DirExistsTitle",
        "DirNameTooLong", "DiskSpaceGBLabel", "DiskSpaceMBLabel", "DiskSpaceWarning", "DiskSpaceWarningTitle",
        "DontCloseApplications", "DownloadingLabel2", "ErrorChangingAttr", "ErrorCloseApplications", "ErrorCopying",
        "ErrorCreatingDir", "ErrorCreatingTemp", "ErrorDownloadAborted", "ErrorDownloadFailed", "ErrorDownloading",
        "ErrorDownloadSizeFailed", "ErrorExecutingProgram", "ErrorExtracting", "ErrorExtractionAborted",
        "ErrorExtractionFailed", "ErrorFileSize", "ErrorFunctionFailed", "ErrorFunctionFailedNoCode",
        "ErrorFunctionFailedWithMessage", "ErrorIniEntry", "ErrorInternal2", "ErrorOpeningReadme", "ErrorProgress",
        "ErrorReadingExistingDest", "ErrorReadingSource", "ErrorRegCreateKey", "ErrorRegisterServer",
        "ErrorRegisterTypeLib", "ErrorRegOpenKey", "ErrorRegSvr32Failed", "ErrorRegWriteKey", "ErrorRenamingTemp",
        "ErrorReplacingExistingFile", "ErrorRestartingComputer", "ErrorRestartReplace", "ErrorTooManyFilesInDir",
        "ExistingFileNewerSelectAction", "ExistingFileNewer2", "ExistingFileNewerOverwriteExisting",
        "ExistingFileNewerKeepExisting", "ExistingFileNewerOverwriteOrKeepAll", "ExistingFileReadOnly2",
        "ExistingFileReadOnlyRetry", "ExistingFileReadOnlyKeepExisting", "ExitSetupMessage", "ExitSetupTitle",
        "ExtractingLabel", "FileAbortRetryIgnoreSkipNotRecommended", "FileAbortRetryIgnoreIgnoreNotRecommended",
        "FileExistsSelectAction", "FileExists2", "FileExistsOverwriteExisting", "FileExistsKeepExisting",
        "FileExistsOverwriteOrKeepAll", "FileNotInDir2", "FinishedRestartLabel", "FinishedRestartMessage",
        "FullInstallation", "GroupNameTooLong", "IncorrectPassword", "InfoAfterClickLabel", "InfoAfterLabel",
        "InfoBeforeClickLabel", "InfoBeforeLabel", "InvalidDirName", "InvalidDrive", "InvalidGroupName",
        "InvalidParameter", "InvalidPath", "LastErrorMessage", "LdrCannotCreateTemp", "LdrCannotExecTemp",
        "LicenseAccepted", "LicenseLabel", "LicenseLabel3", "LicenseNotAccepted", "MustEnterGroupName",
        "NewFolderName", "NoProgramGroupCheck2", "NoRadio", "NotOnThisPlatform", "NoUninstallWarning",
        "NoUninstallWarningTitle", "OnlyAdminCanUninstall", "OnlyOnTheseArchitectures", "OnlyOnThisPlatform",
        "PasswordEditLabel", "PasswordLabel1", "PasswordLabel3", "PathLabel", "PowerUserPrivilegesRequired",
        "PrepareToInstallNeedsRestart", "PreparingDesc", "PreviousInstallNotCompleted",
        "PrivilegesRequiredOverrideTitle", "PrivilegesRequiredOverrideInstruction",
        "PrivilegesRequiredOverrideText1", "PrivilegesRequiredOverrideText2", "PrivilegesRequiredOverrideAllUsers",
        "PrivilegesRequiredOverrideAllUsersRecommended", "PrivilegesRequiredOverrideCurrentUser",
        "PrivilegesRequiredOverrideCurrentUserRecommended", "ReadyLabel2b", "ReadyMemoComponents", "ReadyMemoDir",
        "ReadyMemoGroup", "ReadyMemoTasks", "ReadyMemoType", "ReadyMemoUserInfo", "RetryCancelCancel",
        "RetryCancelRetry", "RetryCancelSelectAction", "RunEntryExec", "RunEntryShellExec", "SelectComponentsDesc",
        "SelectComponentsLabel2", "SelectDirectoryLabel", "SelectDiskLabel2", "SelectLanguageLabel",
        "SelectLanguageTitle", "SelectStartMenuFolderBrowseLabel", "SelectStartMenuFolderDesc",
        "SelectStartMenuFolderLabel3", "SelectTasksDesc", "SelectTasksLabel2", "SetupAborted", "SetupAlreadyRunning",
        "SetupAppRunningError", "SetupFileCorrupt", "SetupFileCorruptOrWrongVer", "SetupFileMissing",
        "SetupLdrStartupMessage", "SharedFileNameLabel", "SharedFileLocationLabel", "ShowReadmeCheck",
        "ShutdownBlockReasonInstallingApp", "ShutdownBlockReasonUninstallingApp", "SourceDoesntExist",
        "SourceIsCorrupted", "SourceVerificationFailed", "StatusClosingApplications", "StatusCreateDirs",
        "StatusCreateIcons", "StatusCreateIniEntries", "StatusCreateRegistryEntries", "StatusDownloadFiles",
        "StatusRegisterFiles", "StatusRestartingApplications", "StatusRollback", "StatusSavingUninstall",
        "StatusRunProgram", "StatusUninstalling", "StopDownload", "StopExtraction", "UninstallDataCorrupted",
        "UninstallDisplayNameMark", "UninstallDisplayNameMarks", "UninstallDisplayNameMark32Bit",
        "UninstallDisplayNameMark64Bit", "UninstallDisplayNameMarkAllUsers", "UninstallDisplayNameMarkCurrentUser",
        "UninstalledAndNeedsRestart", "UninstallAppRunningError", "UninstallNotFound", "UninstallOnlyOnWin64",
        "UninstallOpenError", "UninstallUnknownEntry", "UninstallUnsupportedVer", "UserInfoDesc", "UserInfoName",
        "UserInfoNameRequired", "UserInfoOrg", "UserInfoSerial", "VerificationFileHashIncorrect",
        "VerificationFileNameIncorrect", "VerificationFileSizeIncorrect", "VerificationFileTagIncorrect",
        "VerificationKeyNotFound", "VerificationSignatureDoesntExist", "VerificationSignatureInvalid",
        "WindowsServicePackRequired", "WindowsVersionNotSupported", "WinVersionTooHighError",
        "WinVersionTooLowError", "WizardInfoAfter", "WizardInfoBefore", "WizardInstalling", "WizardLicense",
        "WizardPassword", "WizardPreparing", "WizardReady", "WizardSelectDir", "WizardSelectComponents",
        "WizardSelectProgramGroup", "WizardSelectTasks", "WizardUninstalling", "WizardUserInfo", "YesRadio",
)
# Names the hand-written file already defined before OP-17 was completed.
ORIGINAL_NAMES = (
    "SetupAppTitle", "SetupWindowTitle", "UninstallAppTitle", "UninstallAppFullTitle", "InformationTitle", "ConfirmTitle",
    "ErrorTitle", "ButtonBack", "ButtonNext", "ButtonInstall", "ButtonOK", "ButtonCancel", "ButtonYes", "ButtonYesToAll",
    "ButtonNo", "ButtonNoToAll", "ButtonFinish", "ButtonBrowse", "WelcomeLabel1", "WelcomeLabel2", "SelectDirLabel3",
    "SelectDirBrowseLabel", "SelectDirDesc", "SelectDirLabel", "ReadyLabel1", "ReadyLabel2a", "InstallingLabel",
    "StatusExtractFiles", "FinishedHeadingLabel", "FinishedLabelNoIcons", "FinishedLabel", "ClickFinish",
    "ConfirmUninstall", "UninstallStatusLabel", "UninstalledAll", "UninstalledMost",
)
CUSTOM_NAMES = (
    "NameAndVersion", "AdditionalIcons", "CreateDesktopIcon", "CreateQuickLaunchIcon", "ProgramOnTheWeb",
    "UninstallProgram", "LaunchProgram", "AssocFileExtension", "AssocingFileExtension",
    "AutoStartProgramGroupDescription", "AutoStartProgram", "AddonHostProgramNotFound",
)
# Placeholders of the English Default.isl text (order does not matter, repeats do).
ENGLISH_TOKENS = {
    "AboutSetupMessage": "%1 %2 %3 %1 %4", "ApplicationsFound": "", "BadDirName32": "%1", "BadGroupName": "%1",
    "ComponentSize1": "%1", "ComponentSize2": "%1", "ComponentsDiskSpaceGBLabel": "[gb]",
    "ComponentsDiskSpaceMBLabel": "[mb]", "DiskSpaceGBLabel": "[gb]", "DiskSpaceMBLabel": "[mb]",
    "DirDoesntExist": "%1", "DirExists": "%1", "DiskSpaceWarning": "%1 %2", "ErrorCreatingDir": "%1",
    "ErrorDownloadFailed": "%1 %2", "ErrorDownloadSizeFailed": "%1 %2", "ErrorExecutingProgram": "%1",
    "ErrorExtractionFailed": "%1", "ErrorFileSize": "%1 %2", "ErrorFunctionFailed": "%1",
    "ErrorFunctionFailedNoCode": "%1", "ErrorFunctionFailedWithMessage": "%1 %2 %3", "ErrorIniEntry": "%1",
    "ErrorInternal2": "%1", "ErrorProgress": "%1 %2", "ErrorRegCreateKey": "%1 %2", "ErrorRegisterServer": "%1",
    "ErrorRegisterTypeLib": "%1", "ErrorRegOpenKey": "%1 %2", "ErrorRegSvr32Failed": "%1", "ErrorRegWriteKey": "%1 %2",
    "ErrorTooManyFilesInDir": "%1", "FileNotInDir2": "%1 %2", "FinishedRestartLabel": "[name]",
    "FinishedRestartMessage": "[name]", "InvalidParameter": "%1", "LastErrorMessage": "%1 %2 %3",
    "NotOnThisPlatform": "%1", "NoUninstallWarning": "%1", "OnlyOnTheseArchitectures": "%1", "OnlyOnThisPlatform": "%1",
    "PrepareToInstallNeedsRestart": "[name]", "PreparingDesc": "[name]", "PreviousInstallNotCompleted": "[name]",
    "PrivilegesRequiredOverrideText1": "[name]", "PrivilegesRequiredOverrideText2": "[name]", "RunEntryExec": "%1",
    "RunEntryShellExec": "%1", "SelectDiskLabel2": "%1", "SelectTasksLabel2": "[name]", "SetupAppRunningError": "%1",
    "UninstallAppRunningError": "%1", "SetupFileMissing": "%1", "SetupLdrStartupMessage": "%1",
    "ShutdownBlockReasonInstallingApp": "%1", "ShutdownBlockReasonUninstallingApp": "%1", "SourceDoesntExist": "%1",
    "SourceVerificationFailed": "%1", "StatusUninstalling": "%1", "UninstallDataCorrupted": "%1",
    "UninstallDisplayNameMark": "%1 %2", "UninstallDisplayNameMarks": "%1 %2 %3", "UninstalledAndNeedsRestart": "%1",
    "UninstallNotFound": "%1", "UninstallOpenError": "%1", "UninstallUnknownEntry": "%1",
    "UninstallUnsupportedVer": "%1", "WindowsServicePackRequired": "%1 %2", "WinVersionTooHighError": "%1 %2",
    "WinVersionTooLowError": "%1 %2", "SetupWindowTitle": "%1", "UninstallAppFullTitle": "%1",
    "WelcomeLabel1": "[name]", "WelcomeLabel2": "[name/ver]", "SelectDirLabel3": "[name]", "ReadyLabel1": "[name]",
    "InstallingLabel": "[name]", "FinishedHeadingLabel": "[name]", "FinishedLabelNoIcons": "[name]",
    "FinishedLabel": "[name]", "ConfirmUninstall": "%1", "UninstallStatusLabel": "%1", "UninstalledAll": "%1",
    "UninstalledMost": "%1", "SelectDirDesc": "[name]",
    "NameAndVersion": "%1 %2", "ProgramOnTheWeb": "%1", "UninstallProgram": "%1", "LaunchProgram": "%1",
    "AssocFileExtension": "%1 %2", "AssocingFileExtension": "%1 %2", "AutoStartProgram": "%1",
    "AddonHostProgramNotFound": "%1",
}
TOKEN = re.compile(r"%\d|\[name(?:/ver)?\]|\[gb\]|\[mb\]")


def parse():
    text = ISL.read_bytes().decode("utf-8-sig")
    sections: dict[str, dict[str, str]] = {}
    current = None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(";"):
            continue
        header = re.fullmatch(r"\[(\w+)\]", line)
        if header:
            current = sections.setdefault(header.group(1), {})
        elif current is not None and "=" in line:
            key, value = line.split("=", 1)
            assert key not in current, f"duplicate {key}"
            current[key] = value
    return sections


class KoreanIslTests(unittest.TestCase):
    def test_file_is_utf8_with_bom(self):
        self.assertTrue(ISL.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_every_default_isl_message_is_translated(self):
        sections = parse()
        messages = sections["Messages"]
        missing = [name for name in WARNED_NAMES + ORIGINAL_NAMES if name not in messages]
        self.assertEqual(missing, [])
        self.assertEqual(len(set(WARNED_NAMES)), len(WARNED_NAMES))
        custom = [name for name in CUSTOM_NAMES if name not in sections.get("CustomMessages", {})]
        self.assertEqual(custom, [])

    def test_no_untranslated_english_text(self):
        for section in parse().values():
            for name, value in section.items():
                stripped = TOKEN.sub("", value)
                if name in ("BeveledLabel", "AboutSetupNote"):
                    self.assertEqual(value, "")
                    continue
                if name in ("ComponentSize1", "ComponentSize2", "UninstallDisplayNameMark", "UninstallDisplayNameMarks"):
                    continue
                self.assertTrue(re.search(r"[가-힣]", stripped) or not re.search(r"[A-Za-z]{4,}", stripped),
                                f"{name} looks untranslated: {value}")

    def test_placeholders_match_english(self):
        sections = parse()
        merged = {**sections["Messages"], **sections.get("CustomMessages", {})}
        for name, tokens in ENGLISH_TOKENS.items():
            if name == "ApplicationsFound":
                continue
            self.assertIn(name, merged)
            self.assertEqual(sorted(TOKEN.findall(merged[name])), sorted(tokens.split()), name)

    def test_accelerators_are_single_ampersand_letters(self):
        for name, value in parse()["Messages"].items():
            for match in re.finditer(r"&(.?)", value):
                self.assertRegex(match.group(1), r"[A-Za-z]", f"{name}: {value}")
            self.assertLessEqual(len(re.findall(r"&", value)), 1, name)

    def test_uninstall_keeps_work_data_notice(self):
        iss = (ROOT / "windows_python" / "setup.iss").read_text(encoding="utf-8-sig")
        self.assertIn("ExpandConstant('{app}')", iss)
        for folder in ("data", "backups", "logs"):
            self.assertRegex(iss, r'Name: "\{app\}\\%s"; Flags: uninsneveruninstall' % folder)
        self.assertNotIn("[UninstallDelete]", iss)
        self.assertIn("그대로 남아 있습니다", iss)
        self.assertIn("Korean.isl", iss)


    def test_installer_closes_running_app_without_mutex(self):
        iss = (ROOT / "windows_python" / "setup.iss").read_text(encoding="utf-8-sig")
        self.assertRegex(iss, r"(?m)^CloseApplications=force$")
        self.assertRegex(iss, r"(?m)^RestartApplications=no$")
        self.assertNotRegex(iss, r"(?m)^AppMutex=")
        messages = parse()["Messages"]
        for name in ("ApplicationsFound", "ApplicationsFound2", "CloseApplications", "DontCloseApplications",
                     "ErrorCloseApplications", "StatusClosingApplications", "StatusRestartingApplications"):
            self.assertIn(name, messages)

    def test_uninstall_ends_running_app_from_install_folder(self):
        iss = (ROOT / "windows_python" / "setup.iss").read_text(encoding="utf-8-sig")
        code = iss[iss.index("[Code]"):]
        # WMI scan of Win32_Process, matched by full path under {app} (never by name alone), then Terminate.
        self.assertIn("WbemScripting.SWbemLocator", code)
        self.assertIn("Win32_Process", code)
        self.assertIn("ExecutablePath", code)
        self.assertIn("ExpandConstant('{app}')", code)
        self.assertIn("Proc.Terminate()", code)
        self.assertIn("Copy(ExePath, 1, Length(Prefix)) = Prefix", code)
        self.assertIn("Prefix := Lowercase(LongPath(ExpandConstant('{app}'))) + '\\';", code)
        # Both sides are compared in long-path form: an 8.3 {app} (/DIR=C:\\Users\\RUNNER~1...) must still match.
        self.assertIn("external 'GetLongPathNameW@kernel32.dll stdcall';", code)
        self.assertIn("ExePath := Lowercase(LongPath(ExePath));", code)
        # Called at the start of the uninstall step, before files are deleted, and not only when not silent.
        step = code[code.index("procedure CurUninstallStepChanged("):]
        self.assertRegex(step, r"if CurUninstallStep = usUninstall then\s+begin\s+CloseRunningApp;")
        self.assertIn("Sleep(", code)
        # --mcp-unregister still runs from {app}; the mutex stays out and user data folders stay.
        self.assertIn('Parameters: "--mcp-unregister"', iss)
        self.assertNotRegex(iss, r"(?m)^AppMutex=")
        self.assertNotIn("[UninstallDelete]", iss)


if __name__ == "__main__":
    unittest.main()