; Instalador de SAVER (Inno Setup 6). Se compila con build_exe.bat o abriendo este archivo en Inno Setup.
; Instala por usuario (sin pedir administrador) en %LOCALAPPDATA%\SAVER, donde el programa puede escribir
; su estado, cola y log. Pregunta en qué PC se instala y, si se lo pide, lo deja iniciando con Windows.
#include "pcs.inc"
#define AppName "SAVER - Nodo PILAR"
#define AppVersion "1.4.0"

[Setup]
AppId={{363C2C4C-6608-440F-8D4C-988D7A6A47B6}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=SAVERNET
DefaultDirName={localappdata}\SAVER
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=installer
OutputBaseFilename=SAVER_setup_{#AppVersion}
SetupIconFile=icons\saver.ico
UninstallDisplayIcon={app}\SAVER.exe
Compression=lzma2
SolidCompression=yes
CloseApplications=yes

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "autostart"; Description: "Iniciar SAVER al iniciar Windows"
Name: "desktopicon"; Description: "Crear un acceso directo en el escritorio"; Flags: unchecked

[Files]
Source: "build\saver_app.dist\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; la configuración no se pisa al actualizar
Source: "config.json"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall

[Icons]
Name: "{autoprograms}\SAVER"; Filename: "{app}\SAVER.exe"; IconFilename: "{app}\icons\saver.ico"
Name: "{autodesktop}\SAVER"; Filename: "{app}\SAVER.exe"; IconFilename: "{app}\icons\saver.ico"; Tasks: desktopicon

[Registry]
; mismo nombre y formato que usa la opción "Iniciar con Windows" del programa
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "SAVER-{code:PcSel}"; ValueData: """{app}\SAVER.exe"" --config ""{app}\config.json"" --pc ""{code:PcSel}"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\SAVER.exe"; Description: "Iniciar SAVER ahora"; Flags: nowait postinstall skipifsilent

[Code]
var
  PcPage: TInputOptionWizardPage;
  Pcs: TStringList;

procedure InitializeWizard;
var
  s: String;
  i, k, sel: Integer;
begin
  Pcs := TStringList.Create;
  s := '{#PCS}';
  while s <> '' do
  begin
    k := Pos(',', s);
    if k = 0 then
    begin
      Pcs.Add(Trim(s));
      s := '';
    end
    else
    begin
      Pcs.Add(Trim(Copy(s, 1, k - 1)));
      s := Copy(s, k + 1, Length(s));
    end;
  end;
  PcPage := CreateInputOptionPage(wpSelectDir, 'PC del nodo', '¿En qué PC se instala SAVER?',
    'Cada PC recolecta sólo sus equipos. Elegí el nombre de esta PC.', True, False);
  sel := 0;
  for i := 0 to Pcs.Count - 1 do
  begin
    PcPage.Add(Pcs[i]);
    if CompareText(Pcs[i], GetComputerNameString) = 0 then
      sel := i;
  end;
  PcPage.SelectedValueIndex := sel;
end;

function PcSel(Param: String): String;
begin
  Result := Pcs[PcPage.SelectedValueIndex];
end;

procedure CerrarSaver;
var
  rc: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM SAVER.exe', '', SW_HIDE, ewWaitUntilTerminated, rc);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  CerrarSaver;
  Result := '';
end;

function InitializeUninstall: Boolean;
begin
  CerrarSaver;
  Result := True;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    SaveStringToFile(ExpandConstant('{app}\ultima_pc.txt'), PcSel(''), False);
end;
