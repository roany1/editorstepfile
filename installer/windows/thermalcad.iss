; Inno Setup 6 script - Windows x64 installer
; iscc /DAppVersion=0.1.0 /DSourceDir=..\..\dist\ThermalCADStudio installer\windows\thermalcad.iss
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\ThermalCADStudio"
#endif

[Setup]
AppId={{6F1C2B54-3E7A-4C55-9B7E-7D3C1A2B9E10}
AppName=Thermal CAD Studio Professional
AppVersion={#AppVersion}
AppPublisher=Roany Romano
DefaultDirName={autopf}\Thermal CAD Studio Professional
DefaultGroupName=Thermal CAD Studio Professional
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\..\dist
OutputBaseFilename=ThermalCADStudio-{#AppVersion}-win-x64-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
LicenseFile=..\..\LICENSE
ChangesAssociations=yes
PrivilegesRequiredOverridesAllowed=dialog

[Languages]
Name: "italian"; MessagesFile: "compiler:Languages\Italian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Thermal CAD Studio Professional"; Filename: "{app}\ThermalCADStudio.exe"
Name: "{autodesktop}\Thermal CAD Studio Professional"; Filename: "{app}\ThermalCADStudio.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked
Name: "assoc"; Description: "Associate .tcad files"; Flags: checkedonce

[Registry]
Root: HKA; Subkey: "Software\Classes\.tcad"; ValueType: string; ValueData: "ThermalCADStudio.Project"; Flags: uninsdeletevalue; Tasks: assoc
Root: HKA; Subkey: "Software\Classes\ThermalCADStudio.Project"; ValueType: string; ValueData: "Thermal CAD Project"; Flags: uninsdeletekey; Tasks: assoc
Root: HKA; Subkey: "Software\Classes\ThermalCADStudio.Project\shell\open\command"; ValueType: string; ValueData: """{app}\ThermalCADStudio.exe"" ""%1"""; Tasks: assoc

[Run]
Filename: "{app}\ThermalCADStudio.exe"; Description: "{cm:LaunchProgram,Thermal CAD Studio Professional}"; Flags: nowait postinstall skipifsilent
