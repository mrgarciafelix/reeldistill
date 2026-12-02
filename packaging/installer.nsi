; ReelDistill installer (NSIS). Built by packaging/build.py:
;   makensis -DVERSION=0.2.0 -DAPPDIR=dist/ReelDistill -DOUTFILE=dist/ReelDistill-Setup-0.2.0.exe -DICON=packaging/icon.ico installer.nsi
;
; Per-user install: no administrator rights, nothing outside the user's own folders. Settings, keys, the Instagram
; login and the speech model live outside the install folder, so updates keep them.

Unicode true
ManifestDPIAware true
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 64

!ifndef VERSION
  !define VERSION "0.0.0"
!endif
!ifndef APPDIR
  !error "APPDIR (the built app folder) is required"
!endif
!ifndef OUTFILE
  !define OUTFILE "ReelDistill-Setup-${VERSION}.exe"
!endif

!define APPNAME "ReelDistill"
!define EXE "ReelDistill.exe"
!define UNINSTALLER "Uninstall ReelDistill.exe"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\ReelDistill"

Name "${APPNAME}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\${APPNAME}"
InstallDirRegKey HKCU "Software\${APPNAME}" "InstallDir"
BrandingText "${APPNAME} ${VERSION}"
ShowInstDetails nevershow
ShowUninstDetails nevershow

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${APPNAME}"
VIAddVersionKey "FileDescription" "${APPNAME} installer"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "MIT License"

!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"

!ifdef ICON
  !define MUI_ICON "${ICON}"
  !define MUI_UNICON "${ICON}"
!endif
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Install ReelDistill ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "ReelDistill turns your saved Instagram collections into one handbook: every idea once, with its sources and a fact-check.$\r$\n$\r$\nEverything it needs comes with it. There's nothing else to install and no command line.$\r$\n$\r$\nIf ReelDistill is open, Setup closes it first. Your collections and settings are kept.$\r$\n$\r$\nClick Next to install it for your Windows account."
!define MUI_FINISHPAGE_TITLE "ReelDistill is installed"
!define MUI_FINISHPAGE_TEXT "Open it from the Start menu or the desktop shortcut. The first start takes a little longer."
!define MUI_FINISHPAGE_RUN "$INSTDIR\${EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "Open ReelDistill now"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

; Close a running ReelDistill (the window, its engine and any ffmpeg it started) so its files can be replaced or
; removed. Setup is a 32-bit program and the app is 64-bit: with file system redirection off, $SYSDIR is the real
; System32, so this runs the 64-bit PowerShell; Win32_Process gives every process's path whatever its bitness. The
; folder goes in an environment variable, so no folder name (O'Brien, José) can break the command.
!macro StopApp
  StrCpy $R9 "$INSTDIR\"
  System::Call 'Kernel32::SetEnvironmentVariable(t "REELDISTILL_INSTDIR", t R9)'
  ${DisableX64FSRedirection}
  nsExec::Exec `"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process | Where-Object { $$_.ExecutablePath -and $$_.ExecutablePath.StartsWith($$env:REELDISTILL_INSTDIR, [System.StringComparison]::OrdinalIgnoreCase) } | ForEach-Object { Stop-Process -Id $$_.ProcessId -Force -ErrorAction SilentlyContinue }"`
  Pop $0
  ${EnableX64FSRedirection}
  Sleep 800
!macroend

Section "Install"
  SetShellVarContext current
  !insertmacro StopApp
  ; Replace the previous version's program files. User data lives elsewhere and is kept.
  RMDir /r "$INSTDIR\resources"
  RMDir /r "$INSTDIR\locales"
  SetOutPath "$INSTDIR"
  File /r "${APPDIR}\*"
  WriteUninstaller "$INSTDIR\${UNINSTALLER}"

  CreateShortcut "$SMPROGRAMS\${APPNAME}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\${EXE}" 0
  CreateShortcut "$DESKTOP\${APPNAME}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\${EXE}" 0

  WriteRegStr HKCU "Software\${APPNAME}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayName" "${APPNAME}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "Publisher" "${APPNAME}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayIcon" "$INSTDIR\${EXE}"
  WriteRegStr HKCU "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "UninstallString" '"$INSTDIR\${UNINSTALLER}"'
  WriteRegStr HKCU "${UNINSTKEY}" "QuietUninstallString" '"$INSTDIR\${UNINSTALLER}" /S'
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKCU "${UNINSTKEY}" "EstimatedSize" "$0"
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  !insertmacro StopApp
  Delete "$SMPROGRAMS\${APPNAME}.lnk"
  Delete "$DESKTOP\${APPNAME}.lnk"
  ; Remove the whole folder only when it's the app's own folder (it ends in \ReelDistill). If someone installed
  ; into another folder with /D=, remove just the app's files there.
  ${GetFileName} "$INSTDIR" $R0
  StrCmp $R0 "${APPNAME}" 0 partial
  RMDir /r "$INSTDIR"
  Goto removed
  partial:
  Delete "$INSTDIR\${EXE}"
  Delete "$INSTDIR\${UNINSTALLER}"
  RMDir /r "$INSTDIR\resources"
  RMDir /r "$INSTDIR\locales"
  removed:
  DeleteRegKey HKCU "${UNINSTKEY}"
  DeleteRegKey HKCU "Software\${APPNAME}"
  IfSilent keep
  MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "Also delete ReelDistill's settings, Instagram login and speech model?$\r$\n$\r$\nYour collections and handbooks (in Documents\ReelDistill) are kept either way." IDNO keep
  RMDir /r "$APPDATA\${APPNAME}"
  RMDir /r "$LOCALAPPDATA\${APPNAME}"
  keep:
SectionEnd
