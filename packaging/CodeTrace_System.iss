#ifndef AppVersion
  #define AppVersion "2.0.2"
#endif
#ifndef SourceDir
  #define SourceDir "..\release-output\install"
#endif
[Setup]
AppId={{53C7993C-ED7B-48DD-B901-71E8BF5BC388}
AppName=CodeTrace
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\CodeTrace_System
DefaultGroupName=CodeTrace
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
DisableDirPage=no
DisableWelcomePage=no
DisableProgramGroupPage=yes
UsePreviousAppDir=yes
UsePreviousTasks=yes
AppMutex=CodeTraceSystem.Running
CloseApplications=no
RestartApplications=no
UninstallDisplayIcon={app}\CodeTrace_System.exe
OutputDir=..\release-output
OutputBaseFilename=CodeTrace_System-{#AppVersion}-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=assets\CodeTrace_System.ico
[Languages]
Name: "chinesesimp"; MessagesFile: "ChineseSimplified.isl"
[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "快捷方式"
[Files]
Source: "{#SourceDir}\CodeTrace_System.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\CodeTraceUpdater.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\current.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\versions\{#AppVersion}\*"; DestDir: "{app}\versions\{#AppVersion}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceDir}\codetrace-install.marker"; DestDir: "{app}"; Flags: uninsneveruninstall
[InstallDelete]
Type: files; Name: "{autodesktop}\CodeTrace System.lnk"
Type: files; Name: "{userprograms}\CodeTrace System\CodeTrace System.lnk"
Type: files; Name: "{userprograms}\CodeTrace System\卸载 CodeTrace System.lnk"
Type: dirifempty; Name: "{userprograms}\CodeTrace System"
[Icons]
Name: "{autodesktop}\CodeTrace"; Filename: "{app}\CodeTrace_System.exe"; IconFilename: "{app}\CodeTrace_System.exe"; Tasks: desktopicon; AppUserModelID: "CodeTrace.Desktop"
Name: "{userprograms}\CodeTrace\CodeTrace"; Filename: "{app}\CodeTrace_System.exe"; AppUserModelID: "CodeTrace.Desktop"
Name: "{userprograms}\CodeTrace\卸载 CodeTrace"; Filename: "{uninstallexe}"
[Run]
Filename: "{app}\CodeTrace_System.exe"; Description: "启动 CodeTrace"; Flags: nowait postinstall skipifsilent
[Code]
var DeleteData: Boolean;
function NextButtonClick(CurPageID: Integer): Boolean;
var Probe: String;
begin
  Result := True;
  if CurPageID = wpSelectDir then begin
    if DirExists(ExpandConstant('{app}\versions')) and not FileExists(ExpandConstant('{app}\codetrace-install.marker')) then begin
      MsgBox('请选择空目录，不将已有文件夹作为程序版本目录。', mbError, MB_OK);
      Result := False;
      exit;
    end;
    ForceDirectories(ExpandConstant('{app}'));
    Probe := ExpandConstant('{app}\codetrace-write-test.tmp');
    Result := SaveStringToFile(Probe, 'test', False);
    DeleteFile(Probe);
    if not Result then MsgBox('所选目录不可写，请选择当前用户可写的目录。', mbError, MB_OK);
  end;
end;
function InitializeUninstall(): Boolean;
var Dialog: TSetupForm; DataOption: TNewCheckBox; Details: TNewStaticText;
    ContinueButton, CancelButton: TNewButton;
begin
  Result := not CheckForMutexes('CodeTraceSystem.Running');
  if not Result then begin
    MsgBox('请正常关闭 CodeTrace 及正在运行的任务后再卸载。', mbError, MB_OK);
    exit;
  end;
  DeleteData := False;
  if UninstallSilent then exit;
  Dialog := CreateCustomForm(ScaleX(520), ScaleY(170), False, False);
  try
    Dialog.Caption := '卸载 CodeTrace';
    Dialog.ClientWidth := ScaleX(520);
    Dialog.ClientHeight := ScaleY(170);
    Details := TNewStaticText.Create(Dialog);
    Details.Parent := Dialog;
    Details.SetBounds(ScaleX(20), ScaleY(18), ScaleX(480), ScaleY(52));
    Details.AutoSize := False;
    Details.WordWrap := True;
    Details.Caption := '默认只删除程序和快捷方式，保留本机数据。外部项目目录和原始 ZIP 不会删除。';
    DataOption := TNewCheckBox.Create(Dialog);
    DataOption.Parent := Dialog;
    DataOption.SetBounds(ScaleX(20), ScaleY(78), ScaleX(480), ScaleY(24));
    DataOption.Caption := '同时删除本机数据（模型密钥、项目历史、聊天与缓存）';
    DataOption.Checked := False;
    ContinueButton := TNewButton.Create(Dialog);
    ContinueButton.Parent := Dialog;
    ContinueButton.SetBounds(ScaleX(290), ScaleY(125), ScaleX(100), ScaleY(28));
    ContinueButton.Caption := '继续卸载';
    ContinueButton.ModalResult := mrOk;
    ContinueButton.Default := True;
    CancelButton := TNewButton.Create(Dialog);
    CancelButton.Parent := Dialog;
    CancelButton.SetBounds(ScaleX(400), ScaleY(125), ScaleX(100), ScaleY(28));
    CancelButton.Caption := '取消';
    CancelButton.ModalResult := mrCancel;
    CancelButton.Cancel := True;
    Result := Dialog.ShowModal = mrOk;
    if Result then DeleteData := DataOption.Checked;
  finally
    Dialog.Free;
  end;
end;
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then begin
    { Only app-owned version files from incremental upgrades, never the chosen directory itself. }
    if FileExists(ExpandConstant('{app}\codetrace-install.marker')) then begin
      DelTree(ExpandConstant('{app}\versions'), True, True, True);
      DeleteFile(ExpandConstant('{app}\current.json'));
      DeleteFile(ExpandConstant('{app}\CodeTraceUpdater.exe'));
      DeleteFile(ExpandConstant('{app}\CodeTraceUpdater.pending.exe'));
      DeleteFile(ExpandConstant('{app}\codetrace-install.marker'));
    end;
    if DeleteData then begin
      DelTree(ExpandConstant('{localappdata}\CodeTrace_System'), True, True, True);
      RegDeleteKeyIncludingSubkeys(HKCU, 'Software\ASTSystem\CodeLens');
    end;
  end;
end;
