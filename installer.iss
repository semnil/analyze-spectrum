; Inno Setup script for analyze-spectrum

#define MyAppName "Spectrum Analyzer"
#ifndef MyAppVersion
  #define MyAppVersion "dev"
#endif
#define MyAppExeName "analyze-spectrum.exe"
#ifndef MyAppMutex
  #error MyAppMutex is passed by build.py (/DMyAppMutex=, the mutex_name in src/analyze_spectrum/update.py)
#endif

[Setup]
AppId={{B8C4D5E6-F7A8-9012-3456-789ABCDEF012}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
OutputDir=installer_output
OutputBaseFilename=SpectrumAnalyzer-{#MyAppVersion}-setup
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName={#MyAppName}
LicenseFile=THIRD_PARTY_LICENSES.txt

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
; The uninstaller's shortcut of the versions that named it in English in every language.
Type: files; Name: "{group}\Uninstall {#MyAppName}.lnk"

[Files]
Source: "dist\analyze-spectrum\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

#include "vendor\py-analyze-common\installer\auto_update.iss"
