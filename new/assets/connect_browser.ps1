param(
  [Parameter(Mandatory=$true)][string]$BrowserExe,
  [Parameter(Mandatory=$true)][string]$ProcessName,
  [Parameter(Mandatory=$true)][string]$ExtensionPath,
  [Parameter(Mandatory=$true)][string]$ExtensionsUrl
)
$ErrorActionPreference = 'Stop'
# Windows PowerShell 5.1 treats BOM-less scripts as the active ANSI code page.
# This file is shipped as UTF-8 with BOM; also force structured stdout/stderr to UTF-8.
$script:Utf8Encoding = New-Object System.Text.UTF8Encoding -ArgumentList $false
[Console]::OutputEncoding = $script:Utf8Encoding
$OutputEncoding = $script:Utf8Encoding
$script:CurrentStage = 'initialization'
$script:LastUiaError = ''
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Windows.Forms
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Text;
using System.Runtime.InteropServices;
public delegate bool JarvisEnumWindowsProc(IntPtr hWnd, IntPtr lParam);
public static class JarvisConnectWin {
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] public static extern bool EnumWindows(JarvisEnumWindowsProc callback, IntPtr data);
  public static IntPtr[] GetTopLevelWindows() {
    var handles = new List<IntPtr>();
    EnumWindows(delegate(IntPtr h, IntPtr data) { handles.Add(h); return true; }, IntPtr.Zero);
    return handles.ToArray();
  }
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint flags, uint dx, uint dy, uint data, UIntPtr extraInfo);
  [DllImport("user32.dll")] public static extern IntPtr FindWindowEx(IntPtr p, IntPtr a, string c, string t);
  [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint attach, uint attachTo, bool value);
  [DllImport("user32.dll")] public static extern bool AllowSetForegroundWindow(uint pid);
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  [DllImport("kernel32.dll", SetLastError=true)] public static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
  [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] public static extern bool QueryFullProcessImageName(IntPtr process, uint flags, StringBuilder name, ref uint size);
  [DllImport("kernel32.dll")] public static extern bool CloseHandle(IntPtr h);
  [DllImport("oleacc.dll")] public static extern int AccessibleObjectFromWindow(IntPtr h, uint id, ref Guid iid, [MarshalAs(UnmanagedType.IUnknown)] out object o);
}
'@

function Emit($ok, $message, $code='UNSPECIFIED', $detail='') {
  [ordered]@{
    ok=[bool]$ok
    stage=[string]$script:CurrentStage
    code=[string]$code
    message=[string]$message
    detail=[string]$detail
  } | ConvertTo-Json -Compress -Depth 4
}
function Fail($code, $message, $detail='') {
  Emit $false $message $code $detail
}
function ImagePath([IntPtr]$h) {
  if ($h -eq [IntPtr]::Zero) { return '' }
  [uint32]$pid = 0
  $null = [JarvisConnectWin]::GetWindowThreadProcessId($h, [ref]$pid)
  if (-not $pid) { return '' }
  $proc = [JarvisConnectWin]::OpenProcess(0x1000, $false, $pid)
  if ($proc -eq [IntPtr]::Zero) { return '' }
  try {
    $sb = New-Object System.Text.StringBuilder 32768
    [uint32]$len = 32768
    if ([JarvisConnectWin]::QueryFullProcessImageName($proc, 0, $sb, [ref]$len)) { return $sb.ToString() }
    return ''
  } finally { $null = [JarvisConnectWin]::CloseHandle($proc) }
}
function GetTopLevelWindows {
  return [JarvisConnectWin]::GetTopLevelWindows()
}
function BrowserHandle {
  $expected = [IO.Path]::GetFullPath($BrowserExe)
  $front = [JarvisConnectWin]::GetForegroundWindow()
  $candidates = @()
  foreach ($h in (GetTopLevelWindows)) {
    try {
      $image = ImagePath $h
      if (-not $image) { continue }
      if (-not ([IO.Path]::GetFullPath($image)).Equals($expected, [StringComparison]::OrdinalIgnoreCase)) { continue }
      [uint32]$pid = 0
      $null = [JarvisConnectWin]::GetWindowThreadProcessId($h, [ref]$pid)
      $candidates += [pscustomobject]@{
        Handle=$h; Pid=$pid; Foreground=($h -eq $front)
        Visible=[JarvisConnectWin]::IsWindowVisible($h); Minimized=[JarvisConnectWin]::IsIconic($h)
      }
    } catch { $script:LastUiaError = $_.Exception.Message }
  }
  if ($candidates.Count -eq 0) { return [IntPtr]::Zero }
  $selected = $candidates | Sort-Object @{Expression={if ($_.Foreground) {0} elseif ($_.Visible) {1} else {2}}}, @{Expression={if ($_.Minimized) {1} else {0}}} | Select-Object -First 1
  return [IntPtr]$selected.Handle
}
function ActivateBrowser([IntPtr]$h) {
  if ($h -eq [IntPtr]::Zero) { return $false }
  $null = [JarvisConnectWin]::ShowWindow($h, 9) # SW_RESTORE also restores minimized windows
  $null = [JarvisConnectWin]::BringWindowToTop($h)
  [uint32]$targetPid = 0
  $targetThread = [JarvisConnectWin]::GetWindowThreadProcessId($h, [ref]$targetPid)
  $currentThread = [JarvisConnectWin]::GetCurrentThreadId()
  $foreground = [JarvisConnectWin]::GetForegroundWindow()
  [uint32]$foregroundPid = 0
  $foregroundThread = 0
  if ($foreground -ne [IntPtr]::Zero) {
    $foregroundThread = [JarvisConnectWin]::GetWindowThreadProcessId($foreground, [ref]$foregroundPid)
  }
  $attachedCurrent = $false
  $attachedForeground = $false
  try {
    if ($targetThread -and $currentThread -and $targetThread -ne $currentThread) {
      $attachedCurrent = [JarvisConnectWin]::AttachThreadInput($currentThread, $targetThread, $true)
    }
    if ($foregroundThread -and $targetThread -and $foregroundThread -ne $targetThread) {
      $attachedForeground = [JarvisConnectWin]::AttachThreadInput($foregroundThread, $targetThread, $true)
    }
    $null = [JarvisConnectWin]::SetForegroundWindow($h)
    $null = [JarvisConnectWin]::BringWindowToTop($h)
    Start-Sleep -Milliseconds 250
  } finally {
    if ($attachedForeground) { $null = [JarvisConnectWin]::AttachThreadInput($foregroundThread, $targetThread, $false) }
    if ($attachedCurrent) { $null = [JarvisConnectWin]::AttachThreadInput($currentThread, $targetThread, $false) }
  }
  $active = [JarvisConnectWin]::GetForegroundWindow()
  [uint32]$activePid = 0
  if ($active -ne [IntPtr]::Zero) { $null = [JarvisConnectWin]::GetWindowThreadProcessId($active, [ref]$activePid) }
  return ($activePid -eq $targetPid)
}
function Wake([IntPtr]$h) {
  $child = [JarvisConnectWin]::FindWindowEx($h, [IntPtr]::Zero, 'Chrome_RenderWidgetHostHWND', $null)
  foreach ($x in @($child, $h)) {
    if ($x -eq [IntPtr]::Zero) { continue }
    try {
      $iid = [Guid]'618736e0-3c3d-11cf-810c-00aa00389b71'
      $obj = $null
      $null = [JarvisConnectWin]::AccessibleObjectFromWindow($x, [uint32]4294967292, [ref]$iid, [ref]$obj)
      $null = [JarvisConnectWin]::SendMessage($x, 0x3D, [IntPtr]::Zero, [IntPtr](-4))
      $null = [JarvisConnectWin]::SendMessage($x, 0x3D, [IntPtr]::Zero, [IntPtr](-25))
    } catch { $script:LastUiaError = $_.Exception.Message }
  }
}
function RootFor([IntPtr]$h) {
  if ($h -eq [IntPtr]::Zero) { return $null }
  return [System.Windows.Automation.AutomationElement]::FromHandle($h)
}
function All($root) {
  if ($null -eq $root) { return @() }
  return $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
}
function Snapshot($root, [int]$limit=60) {
  if ($null -eq $root) { return 'AutomationElement root is null.' }
  $items = New-Object 'System.Collections.Generic.List[string]'
  try {
    foreach ($e in (All $root)) {
      try {
        $name = [string]$e.Current.Name
        $type = [string]$e.Current.ControlType.ProgrammaticName
        if ($name -or $type) { $items.Add(($type + ':' + $name).Trim()) }
        if ($items.Count -ge $limit) { break }
      } catch { }
    }
  } catch { return 'Tree enumeration error: ' + $_.Exception.Message }
  if ($items.Count -eq 0) { return 'No descendants visible to UI Automation.' }
  return ($items -join ' | ')
}
function FindOne($root, [string]$pattern, [string]$controlType='', [int]$seconds=5) {
  $end = (Get-Date).AddSeconds($seconds)
  do {
    try {
      foreach ($e in (All $root)) {
        try {
          if ([string]$e.Current.Name -match $pattern) {
            if (-not $controlType -or $e.Current.ControlType.ProgrammaticName -eq $controlType) { return $e }
          }
        } catch { $script:LastUiaError = $_.Exception.Message }
      }
    } catch { $script:LastUiaError = $_.Exception.Message }
    Start-Sleep -Milliseconds 250
  } while ((Get-Date) -lt $end)
  return $null
}
function FindWithin($parent, [string]$pattern, [string]$controlType='', [int]$seconds=3) {
  if ($null -eq $parent) { return $null }
  $end = (Get-Date).AddSeconds($seconds)
  do {
    try {
      foreach ($e in $parent.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
        try {
          if ([string]$e.Current.Name -match $pattern) {
            if (-not $controlType -or $e.Current.ControlType.ProgrammaticName -eq $controlType) { return $e }
          }
        } catch { $script:LastUiaError = $_.Exception.Message }
      }
    } catch { $script:LastUiaError = $_.Exception.Message }
    Start-Sleep -Milliseconds 200
  } while ((Get-Date) -lt $end)
  return $null
}
function ClickElement($e) {
  if ($null -eq $e) { return $false }
  try {
    $p = $null
    if ($e.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$p)) { $p.Invoke(); return $true }
    if ($e.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$p)) { $p.Select(); return $true }
    $r = $e.Current.BoundingRectangle
    if ($r.IsEmpty -or $r.Width -lt 2 -or $r.Height -lt 2) { return $false }
    $x = [int]($r.X + $r.Width/2)
    $y = [int]($r.Y + $r.Height/2)
    if (-not [JarvisConnectWin]::SetCursorPos($x, $y)) { return $false }
    Start-Sleep -Milliseconds 100
    [JarvisConnectWin]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 60
    [JarvisConnectWin]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
    return $true
  } catch { $script:LastUiaError = $_.Exception.Message; return $false }
}
function EnsureOn($e, [string]$label) {
  if ($null -eq $e) { return $false }
  try {
    $p = $null
    if ($e.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$p)) {
      if ($p.Current.ToggleState -ne [System.Windows.Automation.ToggleState]::On) { $p.Toggle() }
      Start-Sleep -Milliseconds 650
      $again = $null
      if ($e.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$again)) {
        return ($again.Current.ToggleState -eq [System.Windows.Automation.ToggleState]::On)
      }
      return $false
    }
    return (ClickElement $e)
  } catch { $script:LastUiaError = ($label + ': ' + $_.Exception.Message); return $false }
}
function NavigateToExtensions([IntPtr]$h) {
  if (-not (ActivateBrowser $h)) { return $false }
  try {
    [System.Windows.Forms.SendKeys]::SendWait('^l')
    Start-Sleep -Milliseconds 120
    [System.Windows.Forms.SendKeys]::SendWait($ExtensionsUrl)
    [System.Windows.Forms.SendKeys]::SendWait('{ENTER}')
    Start-Sleep -Milliseconds 1700
    return $true
  } catch { $script:LastUiaError = $_.Exception.Message; return $false }
}

try {
  $script:CurrentStage = 'проверка файлов расширения'
  if (-not (Test-Path -LiteralPath $BrowserExe -PathType Leaf)) { Fail 'BROWSER_EXE_MISSING' 'Исполняемый файл браузера не найден.' $BrowserExe; exit 11 }
  if (-not (Test-Path -LiteralPath $ExtensionPath -PathType Container)) { Fail 'EXTENSION_DIR_MISSING' 'Папка расширения JARVIS не найдена.' $ExtensionPath; exit 12 }
  if (-not (Test-Path -LiteralPath (Join-Path $ExtensionPath 'manifest.json') -PathType Leaf)) { Fail 'MANIFEST_MISSING' 'В папке расширения отсутствует manifest.json.' $ExtensionPath; exit 13 }
  if (-not (Test-Path -LiteralPath (Join-Path $ExtensionPath 'background.js') -PathType Leaf) -or
      -not (Test-Path -LiteralPath (Join-Path $ExtensionPath 'config.js') -PathType Leaf)) {
    Fail 'EXTENSION_FILES_MISSING' 'В папке расширения отсутствуют background.js или config.js.' $ExtensionPath; exit 14
  }

  $script:CurrentStage = 'поиск окна браузера'
  $h = BrowserHandle
  if ($h -eq [IntPtr]::Zero) {
    # Opening the internal page also starts the browser when no window exists.
    Start-Process -FilePath $BrowserExe -ArgumentList @($ExtensionsUrl) | Out-Null
    $until = (Get-Date).AddSeconds(25)
    do {
      Start-Sleep -Milliseconds 350
      $h = BrowserHandle
      if ($h -ne [IntPtr]::Zero) { break }
    } while ((Get-Date) -lt $until)
  }
  if ($h -eq [IntPtr]::Zero) {
    Fail 'BROWSER_WINDOW_NOT_FOUND' 'Процесс браузера запущен или найден, но его верхнеуровневое окно не обнаружено.' ('Проверены все окна Windows через EnumWindows, включая свёрнутые; последнее исключение: ' + $script:LastUiaError)
    exit 15
  }

  $script:CurrentStage = 'активация окна и открытие edge://extensions'
  if (-not (NavigateToExtensions $h)) {
    Fail 'BROWSER_FOCUS_FAILED' 'Не удалось перевести окно браузера на передний план и открыть страницу расширений.' ('HWND=' + $h + '; foreground=' + [JarvisConnectWin]::GetForegroundWindow() + '; ' + $script:LastUiaError)
    exit 16
  }
  Wake $h
  $root = RootFor $h
  if ($null -eq $root) {
    Fail 'UIA_ROOT_FAILED' 'Windows UI Automation не смог получить корневой элемент окна браузера.' ('HWND=' + $h + '; ' + $script:LastUiaError)
    exit 17
  }

  $script:CurrentStage = 'поиск переключателя режима разработчика'
  $dev = FindOne $root '(Developer mode|Режим разработчика)' '' 12
  if ($null -eq $dev) {
    $snapshot = Snapshot $root 80
    Fail 'DEVELOPER_MODE_NOT_EXPOSED' 'Страница расширений открылась, но переключатель Developer mode не появился в дереве доступности Edge.' ('UIA snapshot: ' + $snapshot + '; last UIA error: ' + $script:LastUiaError)
    exit 18
  }
  if (-not (EnsureOn $dev 'Developer mode')) {
    Fail 'DEVELOPER_MODE_TOGGLE_FAILED' 'Элемент режима разработчика найден, но его не удалось включить или подтвердить.' ('Element=' + $dev.Current.Name + '; last UIA error: ' + $script:LastUiaError)
    exit 19
  }
  Start-Sleep -Milliseconds 900
  Wake $h
  $root = RootFor $h

  $script:CurrentStage = 'поиск карточки JARVIS Beta'
  $card = FindOne $root 'JARVIS Beta' '' 5
  if ($null -ne $card) {
    $script:CurrentStage = 'перезагрузка существующего расширения JARVIS Beta'
    $reload = FindOne $root '(Reload|Reload extension|Обновить|Перезагрузить|Перезапустить расширение|Перезапустить)' 'ControlType.Button' 7
    if ($null -eq $reload) {
      $reload = FindWithin $card '(Reload|Reload extension|Обновить|Перезагрузить|Перезапустить расширение|Перезапустить)' '' 4
    }
    if ($null -eq $reload) {
      Fail 'EXTENSION_RELOAD_CONTROL_MISSING' 'Карточка JARVIS Beta найдена, но Edge не предоставил доступную кнопку перезагрузки. Существующее расширение не удалено.' ('Card=' + $card.Current.Name + '; UIA snapshot: ' + (Snapshot $root 80))
      exit 20
    }
    if (-not (ClickElement $reload)) {
      Fail 'EXTENSION_RELOAD_CLICK_FAILED' 'Кнопка перезагрузки JARVIS Beta найдена, но Edge отклонил нажатие.' ('Button=' + $reload.Current.Name + '; ' + $script:LastUiaError)
      exit 21
    }
    Start-Sleep -Milliseconds 1200
    $root = RootFor $h
    $card = FindOne $root 'JARVIS Beta' '' 8
    if ($null -eq $card) {
      Fail 'EXTENSION_CARD_MISSING_AFTER_RELOAD' 'После перезагрузки карточка JARVIS Beta не вернулась на страницу расширений.' (Snapshot $root 80)
      exit 22
    }
  } else {
    $script:CurrentStage = 'загрузка распакованного расширения'
    $load = FindOne $root '(Load unpacked|Загрузить распакованное расширение|Загрузить распакованное)' 'ControlType.Button' 8
    if ($null -eq $load) {
      Fail 'LOAD_UNPACKED_BUTTON_MISSING' 'Не удалось найти кнопку «Загрузить распакованное расширение».' ('UIA snapshot: ' + (Snapshot $root 80) + '; ' + $script:LastUiaError)
      exit 23
    }
    if (-not (ClickElement $load)) {
      Fail 'LOAD_UNPACKED_CLICK_FAILED' 'Кнопка загрузки расширения найдена, но не удалось нажать её.' ('Button=' + $load.Current.Name + '; ' + $script:LastUiaError)
      exit 24
    }
    $dialogHwnd = [IntPtr]::Zero
    $dialogUntil = (Get-Date).AddSeconds(15)
    do {
      $candidateDialog = [JarvisConnectWin]::GetForegroundWindow()
      if ($candidateDialog -ne [IntPtr]::Zero -and $candidateDialog -ne $h) {
        $dialogHwnd = $candidateDialog
        break
      }
      Start-Sleep -Milliseconds 250
    } while ((Get-Date) -lt $dialogUntil)
    if ($dialogHwnd -eq [IntPtr]::Zero) {
      Fail 'FOLDER_DIALOG_NOT_OPENED' 'После нажатия «Загрузить распакованное расширение» не появилось окно выбора папки.' ('Foreground=' + [JarvisConnectWin]::GetForegroundWindow() + '; UIA snapshot: ' + (Snapshot $root 50))
      exit 25
    }
    $script:CurrentStage = 'выбор папки расширения в системном диалоге'
    $dialog = RootFor $dialogHwnd
    if (-not (ActivateBrowser $dialogHwnd)) {
      Fail 'FOLDER_DIALOG_FOCUS_FAILED' 'Окно выбора папки появилось, но не удалось активировать его.' ('HWND=' + $dialogHwnd)
      exit 26
    }
    [System.Windows.Forms.SendKeys]::SendWait('^l')
    Start-Sleep -Milliseconds 150
    [System.Windows.Forms.SendKeys]::SendWait($ExtensionPath)
    [System.Windows.Forms.SendKeys]::SendWait('{ENTER}')
    Start-Sleep -Milliseconds 1000
    $dialogHwnd = [JarvisConnectWin]::GetForegroundWindow()
    $dialog = RootFor $dialogHwnd
    $select = FindOne $dialog '(Select Folder|Select folder|Выбрать папку|Выбор папки|Открыть|Выбрать каталог)' 'ControlType.Button' 6
    if ($null -eq $select -or -not (ClickElement $select)) {
      Fail 'FOLDER_CONFIRM_FAILED' 'Путь расширения был введён, но системный диалог не подтвердил выбор папки.' ('Path=' + $ExtensionPath + '; UIA snapshot: ' + (Snapshot $dialog 50))
      exit 27
    }
    Start-Sleep -Milliseconds 1500
    Wake $h
    $root = RootFor $h
    $card = FindOne $root 'JARVIS Beta' '' 12
    if ($null -eq $card) {
      Fail 'EXTENSION_CARD_NOT_ADDED' 'Edge не показал карточку JARVIS Beta после выбора папки.' ('UIA snapshot: ' + (Snapshot $root 80))
      exit 28
    }
  }

  $script:CurrentStage = 'проверка состояния расширения'
  $card = FindOne $root 'JARVIS Beta' '' 3
  if ($null -eq $card) { $card = FindOne (RootFor $h) 'JARVIS Beta' '' 3 }
  if ($null -eq $card) {
    Fail 'EXTENSION_CARD_LOST' 'Карточка JARVIS Beta исчезла до завершения настройки.'
    exit 29
  }
  # Do not toggle a generic "Enable" control outside this card: that could hit
  # the Developer Mode switch. Only an explicit enable control within the card
  # is eligible.
  $enable = FindWithin $card '(Enable extension|Включить расширение|Включить)' '' 2
  if ($null -ne $enable) {
    if (-not (EnsureOn $enable 'JARVIS Beta enable')) {
      Fail 'EXTENSION_ENABLE_FAILED' 'Карточка JARVIS Beta найдена, но Edge не подтвердил включение расширения.' ('Element=' + $enable.Current.Name)
      exit 30
    }
  }
  Emit $true 'Страница расширений открыта, режим разработчика включён, карточка JARVIS Beta загружена и включена.' 'UIA_SETUP_OK' ('HWND=' + $h + '; extension=' + $ExtensionPath)
  exit 0
} catch {
  $line = 0
  try { $line = [int]$_.InvocationInfo.ScriptLineNumber } catch { }
  $detail = ($_.Exception.GetType().FullName + ': ' + $_.Exception.Message + '; line=' + $line + '; script=' + $_.ScriptStackTrace)
  Fail 'UNHANDLED_POWERSHELL_EXCEPTION' 'Необработанное исключение во время UI Automation.' $detail
  exit 90
}
