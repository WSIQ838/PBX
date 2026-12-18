Unicode true
!include "build/version.nsh"
!define REGKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\PBXDesktopLab"
Name "PBX Desktop Lab"
OutFile "dist/PBX-Desktop-${PRODUCT_VERSION}-x64-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\PBX Desktop Lab"
RequestExecutionLevel user
SetCompressor /SOLID lzma
ShowInstDetails show
ShowUninstDetails show
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

Function .onInit
  SetShellVarContext current
  ; Fixed new per-user lab directory, separate from legacy electron-builder.
  StrCpy $INSTDIR "$LOCALAPPDATA\Programs\PBX Desktop Lab"
  IfFileExists "$INSTDIR\*.*" occupied
  ReadRegStr $0 HKCU "${REGKEY}" "InstallLocation"
  StrCmp $0 "" ready occupied
occupied:
  MessageBox MB_ICONSTOP "Remove the previous PBX Desktop Lab installation before installing. Existing files are not overwritten." /SD IDOK
  SetErrorLevel 1
  Abort
ready:
FunctionEnd

Section "Install"
  ClearErrors
  !include "build/install-files.nsh"
  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  IfErrors install_failed
  CreateShortcut "$SMPROGRAMS\PBX Desktop Lab.lnk" "$INSTDIR\PBX Desktop.exe"
  IfErrors install_failed
  WriteRegStr HKCU "${REGKEY}" "DisplayName" "PBX Desktop Lab"
  WriteRegStr HKCU "${REGKEY}" "DisplayVersion" "${PRODUCT_VERSION}"
  WriteRegStr HKCU "${REGKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${REGKEY}" "UninstallString" '$"$INSTDIR\Uninstall.exe$"'
  WriteRegDWORD HKCU "${REGKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${REGKEY}" "NoRepair" 1
  IfErrors install_failed
  Goto installed
install_failed:
  SetErrorLevel 1
  Abort
installed:
SectionEnd

Function un.onInit
  SetShellVarContext current
  StrCpy $INSTDIR "$LOCALAPPDATA\Programs\PBX Desktop Lab"
  ReadRegStr $0 HKCU "${REGKEY}" "InstallLocation"
  StrCmp $0 $INSTDIR known
  SetErrorLevel 1
  Abort
known:
FunctionEnd

Section "Uninstall"
  ; Delete only files installed by this package. Never recursively delete the
  ; installation directory or application/user data.
  ClearErrors
  !include "build/uninstall-files.nsh"
  ; Missing files and retained directories are expected; preserve unowned data.
  IfFileExists "$INSTDIR\PBX Desktop.exe" uninstall_failed
  Delete "$SMPROGRAMS\PBX Desktop Lab.lnk"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${REGKEY}"
  Goto removed
uninstall_failed:
  MessageBox MB_ICONSTOP "Close PBX Desktop Lab before uninstalling, then retry." /SD IDOK
  SetErrorLevel 1
  Abort
removed:
SectionEnd
