# dpp_bridge.ps1 - Win32 automation bridge for Canon DPP4
param([Parameter(Mandatory=$true)][string]$CmdFile,[Parameter(Mandatory=$true)][string]$OutFile)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

if(-not ('Win.W32' -as [type])) {
Add-Type -Namespace Win -Name W32 -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
[DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr hWndParent, EnumWindowsProc lpEnumFunc, IntPtr lParam);
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
[DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr hWnd, System.Text.StringBuilder s, int max);
[DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassNameW(IntPtr hWnd, System.Text.StringBuilder s, int max);
[DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
[DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr hWnd);
[DllImport("user32.dll")] public static extern bool IsWindow(IntPtr hWnd);
[DllImport("user32.dll")] public static extern bool PostMessageW(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
[DllImport("user32.dll")] public static extern IntPtr SendMessageW(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
[DllImport("user32.dll")] public static extern IntPtr SendMessageW(IntPtr hWnd, uint Msg, IntPtr wParam, System.Text.StringBuilder lParam);
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
[DllImport("user32.dll")] public static extern IntPtr SetFocus(IntPtr hWnd);
[DllImport("user32.dll")] public static extern IntPtr GetFocus();
[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
[DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(POINT p);
[DllImport("user32.dll")] public static extern bool ScreenToClient(IntPtr hWnd, ref POINT p);
[DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr hWnd, ref POINT p);
[DllImport("user32.dll")] public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, IntPtr dwExtraInfo);
[DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
[DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT p);
[DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, int dx, int dy, uint dwData, IntPtr dwExtraInfo);
[DllImport("user32.dll")] public static extern IntPtr ChildWindowFromPointEx(IntPtr hWnd, POINT p, uint flags);
public struct POINT { public int X; public int Y; }
[DllImport("user32.dll")] public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
[DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId2(IntPtr hWnd);
[DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT r);
[DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr hWnd, out RECT r);
[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int cmd);
[DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
[DllImport("user32.dll")] public static extern IntPtr PrintWindow(IntPtr hWnd, IntPtr hdc, uint flags);
[DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr after, int x, int y, int cx, int cy, uint flags);
public struct RECT { public int Left, Top, Right, Bottom; }
'@
}

$WM_SETTEXT=0x000C; $WM_GETTEXT=0x000D; $WM_GETTEXTLENGTH=0x000E; $BM_CLICK=0x00F5
$WM_COMMAND=0x0111; $WM_KEYDOWN=0x0100; $WM_KEYUP=0x0101; $WM_CHAR=0x0102
$TBM_GETPOS=0x0400; $TBM_GETRANGEMIN=0x0401; $TBM_GETRANGEMAX=0x0402; $TBM_SETPOS=0x0405
$CB_GETCOUNT=0x0146; $CB_GETCURSEL=0x0147; $CB_GETLBTEXT=0x0148; $CB_SETCURSEL=0x014E; $CB_GETLBTEXTLEN=0x0149
$CB_SHOWDROPDOWN=0x014F
$LVM_GETITEMCOUNT=0x1004
$CBN_EDITCHANGE=5; $CBN_SELENDOK=9

function Get-WinText([IntPtr]$h){
  $sb=New-Object System.Text.StringBuilder 8192
  [void][Win.W32]::GetWindowTextW($h,$sb,8192); $sb.ToString()
}
function Get-WinClass([IntPtr]$h){
  $sb=New-Object System.Text.StringBuilder 512
  [void][Win.W32]::GetClassNameW($h,$sb,512); $sb.ToString()
}
function Get-DppPids(){ @((Get-Process -Name 'Dpp4Main','Dpp4' -ErrorAction SilentlyContinue).Id) }
function Get-TopWindows([int[]]$pids,$onlyPid){
  $res=New-Object System.Collections.ArrayList
  $cb=[Win.W32+EnumWindowsProc]{ param($h,$l)
    $p=0; [void][Win.W32]::GetWindowThreadProcessId($h,[ref]$p)
    $keep = if($pids.Count -gt 0){ $pids -contains [int]$p } else { $true }
    if($keep){
      $r=New-Object Win.W32+RECT; [void][Win.W32]::GetWindowRect($h,[ref]$r)
      [void]$res.Add([pscustomobject]@{hwnd=[int64]$h; pid=[int]$p; title=(Get-WinText $h); cls=(Get-WinClass $h); visible=[Win.W32]::IsWindowVisible($h); enabled=[Win.W32]::IsWindowEnabled($h); rect=@($r.Left,$r.Top,$r.Right,$r.Bottom)})
    }
    return $true }
  [void][Win.W32]::EnumWindows($cb,[IntPtr]::Zero); $res
}
function Get-ChildList([IntPtr]$parent){
  $res=New-Object System.Collections.ArrayList
  $cb=[Win.W32+EnumWindowsProc]{ param($h,$l)
    $r=New-Object Win.W32+RECT; [void][Win.W32]::GetWindowRect($h,[ref]$r)
    [void]$res.Add([pscustomobject]@{hwnd=[int64]$h; cls=(Get-WinClass $h); text=(Get-WinText $h); visible=[Win.W32]::IsWindowVisible($h); enabled=[Win.W32]::IsWindowEnabled($h); rect=@($r.Left,$r.Top,$r.Right,$r.Bottom)})
    return $true }
  [void][Win.W32]::EnumChildWindows($parent,$cb,[IntPtr]::Zero); $res
}
function Get-MainWindow(){
  $wins=Get-TopWindows (Get-DppPids)
  $w = $wins | Where-Object { $_.visible -and $_.title -match 'Digital Photo Professional 4 - ' } | Select-Object -First 1
  if(-not $w){ $w = $wins | Where-Object { $_.visible -and $_.title -match 'Digital Photo Professional' } | Select-Object -First 1 }
  return $w
}
function Find-WindowByTitle([string]$pattern){
  $wins = Get-TopWindows (Get-DppPids)
  # prefer exact-ish match, exclude main grid window
  $wins | Where-Object { $_.visible -and $_.title -match $pattern } | Select-Object -First 1
}
function Get-Sb([string]$text,[int]$max){
  $sb=New-Object System.Text.StringBuilder $max; [void]$sb.Append($text); $sb
}
function ScrollText([IntPtr]$h,[string]$text){
  $sb = Get-Sb $text 8192
  [void][Win.W32]::SendMessageW($h,$WM_SETTEXT,[IntPtr]::Zero,$sb)
}
function Get-ComboItems([IntPtr]$h){
  $n=[int][Win.W32]::SendMessageW($h,$CB_GETCOUNT,[IntPtr]::Zero,[IntPtr]::Zero)
  $items=New-Object System.Collections.ArrayList
  for($i=0;$i -lt $n;$i++){
    $len=[int][Win.W32]::SendMessageW($h,$CB_GETLBTEXTLEN,[IntPtr]$i,[IntPtr]::Zero)
    if($len -gt 0){
      $sb=New-Object System.Text.StringBuilder ($len+2)
      [void][Win.W32]::SendMessageW($h,$CB_GETLBTEXT,[IntPtr]$i,$sb)
      [void]$items.Add($sb.ToString())
    } else { [void]$items.Add('') }
  }
  return ,$items
}


if(-not ('MsA.Acc' -as [type])) {
Add-Type -Namespace MsA -Name Acc -MemberDefinition @'
[DllImport("oleacc.dll")] public static extern int AccessibleObjectFromWindow(IntPtr hwnd, uint dwId, ref Guid riid, [MarshalAs(UnmanagedType.Interface)] out object ppvObject);
[DllImport("oleacc.dll")] public static extern int AccessibleChildren(object pacc, int start, int num, [Out] object[] children, out int obtained);
'@
}

$req = Get-Content -Raw -Encoding UTF8 $CmdFile | ConvertFrom-Json
$cmd = $req.cmd
$result=[ordered]@{ ok=$false; cmd=$cmd }
try {
switch($cmd){
  'windows' { $result.windows=@(Get-TopWindows (Get-DppPids)); $result.ok=$true }
  'dump' {
    $main=Get-MainWindow
    $rootHwnd = if($req.hwnd){ [IntPtr][int64]$req.hwnd } elseif($main){ [IntPtr][int64]$main.hwnd } else { [IntPtr]::Zero }
    $result.root=@{hwnd=[int64]$rootHwnd; title=(Get-WinText $rootHwnd)}
    $result.children=@(Get-ChildList $rootHwnd); $result.ok=$true
  }
  'find' {
    $w = Find-WindowByTitle $req.title
    if($w){ $result.window=$w; $result.ok=$true } else { $result.error='window not found' }
  }
  'clicktext' {
    $scope = if($req.hwnd){ [IntPtr][int64]$req.hwnd } else { [IntPtr][int64](Get-MainWindow).hwnd }
    $kids = Get-ChildList $scope
    $hits = @($kids | Where-Object { $_.text -eq $req.text -and $_.cls -match 'BUTTON|Button' })
    if($hits.Count -eq 0){ $hits = @($kids | Where-Object { $_.text -match [regex]::Escape($req.text) -and $_.cls -match 'BUTTON|Button' }) }
    if($req.enabledOnly){ $hits = @($hits | Where-Object { $_.enabled }) }
    if($hits.Count -gt 0){
      [void][Win.W32]::PostMessageW([IntPtr][int64]$hits[0].hwnd,$BM_CLICK,[IntPtr]::Zero,[IntPtr]::Zero)
      $result.clicked=$hits[0]; $result.ok=$true
    } else { $result.error='not found'; $result.candidates=@($kids | Where-Object {$_.text -ne ''} | Select-Object -First 50) }
  }
  'clickhwnd' { [void][Win.W32]::PostMessageW([IntPtr][int64]$req.hwnd,$BM_CLICK,[IntPtr]::Zero,[IntPtr]::Zero); $result.ok=$true }
  'settext' {
    ScrollText ([IntPtr][int64]$req.hwnd) $req.text
    $result.ok=$true; $result.now=(Get-WinText ([IntPtr][int64]$req.hwnd))
  }
  'text' { $result.text=(Get-WinText ([IntPtr][int64]$req.hwnd)); $result.ok=$true }
  'track' {
    $h=[IntPtr][int64]$req.hwnd
    $min=[int][Win.W32]::SendMessageW($h,$TBM_GETRANGEMIN,[IntPtr]::Zero,[IntPtr]::Zero)
    $max=[int][Win.W32]::SendMessageW($h,$TBM_GETRANGEMAX,[IntPtr]::Zero,[IntPtr]::Zero)
    $pos=[int][Win.W32]::SendMessageW($h,$TBM_GETPOS,[IntPtr]::Zero,[IntPtr]::Zero)
    if($req.pos -ne $null){
      [void][Win.W32]::SendMessageW($h,$TBM_SETPOS,[IntPtr]1,[IntPtr][int64]$req.pos)
      # notify parent so UI label updates (WM_HSCROLL)
      $r=New-Object Win.W32+RECT; [void][Win.W32]::GetClientRect($h,[ref]$r)
      $wp = ([int64]$req.pos -band 0xFFFF) -bor (5 -shl 16)
      [void][Win.W32]::SendMessageW(([Win.W32]::GetParent($h)),0x0114,[IntPtr][int64]$wp,$h)
      Start-Sleep -Milliseconds 120
      $pos=[int][Win.W32]::SendMessageW($h,$TBM_GETPOS,[IntPtr]::Zero,[IntPtr]::Zero)
    }
    $result.track=@{min=$min;max=$max;pos=$pos}; $result.ok=$true
  }
  'combo' {
    $h=[IntPtr][int64]$req.hwnd
    if($req.action -eq 'items'){ $result.items=@(Get-ComboItems $h) }
    elseif($req.action -eq 'cur'){ $result.sel=[int][Win.W32]::SendMessageW($h,$CB_GETCURSEL,[IntPtr]::Zero,[IntPtr]::Zero); $result.items=@(Get-ComboItems $h) }
    elseif($req.action -eq 'sel'){
      [void][Win.W32]::SendMessageW($h,$CB_SETCURSEL,[IntPtr][int64]$req.index,[IntPtr]::Zero)
      [void][Win.W32]::SendMessageW(([Win.W32]::GetParent($h)),$WM_COMMAND,[IntPtr]([int64](($CBN_SELENDOK -shl 16) -bor $req.ctrlid)),$h)
    }
    elseif($req.action -eq 'set'){
      ScrollText $h $req.text
      $parent=[Win.W32]::GetParent($h)
      [void][Win.W32]::SendMessageW($parent,$WM_COMMAND,[IntPtr]([int64](($CBN_EDITCHANGE -shl 16) -bor $req.ctrlid)),$h)
    }
    $result.ok=$true
  }
  'vk' {
    $h=[IntPtr][int64]$req.hwnd
    $vk=[int]$req.vk
    [void][Win.W32]::PostMessageW($h,$WM_KEYDOWN,[IntPtr][int64]$vk,[IntPtr]1)
    Start-Sleep -Milliseconds 40
    [void][Win.W32]::PostMessageW($h,$WM_KEYUP,[IntPtr][int64]$vk,[IntPtr](-1073741824))
    $result.ok=$true
  }
  'focus' {
    $main=Get-MainWindow
    $h = if($req.hwnd){ [IntPtr][int64]$req.hwnd } else { [IntPtr][int64]$main.hwnd }
    [void][Win.W32]::ShowWindow($h,9); [void][Win.W32]::SetForegroundWindow($h); [void][Win.W32]::SetFocus($h)
    Start-Sleep -Milliseconds 300; $result.hwnd=[int64]$h; $result.ok=$true
  }
  'keys' {
    if($req.hwnd){ [void][Win.W32]::SetForegroundWindow([IntPtr][int64]$req.hwnd); Start-Sleep -Milliseconds 200; [void][Win.W32]::SetFocus([IntPtr][int64]$req.hwnd); Start-Sleep -Milliseconds 150 }
    [System.Windows.Forms.SendKeys]::SendWait($req.text); $result.sent=$req.text; $result.ok=$true
  }
  'shot' {
    $h=[IntPtr][int64]$req.hwnd
    $r=New-Object Win.W32+RECT; [void][Win.W32]::GetWindowRect($h,[ref]$r)
    $w=$r.Right-$r.Left; $hh=$r.Bottom-$r.Top
    $bmp=New-Object System.Drawing.Bitmap $w,$hh
    $g=[System.Drawing.Graphics]::FromImage($bmp)
    $hdc=$g.GetHdc()
    [void][Win.W32]::PrintWindow($h,$hdc,2)
    $g.ReleaseHdc($hdc); $g.Dispose()
    $bmp.Save($req.path,[System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
    $result.path=$req.path; $result.size=@($w,$hh); $result.ok=$true
  }
  'movewin' {
    $h=[IntPtr][int64]$req.hwnd
    [void][Win.W32]::SetWindowPos($h,[IntPtr]::Zero,[int]$req.x,[int]$req.y,[int]$req.w,[int]$req.h,0x0040)
    $result.ok=$true
  }
  'fg' {
    $h=[Win.W32]::GetForegroundWindow()
    $r=New-Object Win.W32+RECT; [void][Win.W32]::GetWindowRect($h,[ref]$r)
    $result.foreground=@{hwnd=[int64]$h; title=(Get-WinText $h); cls=(Get-WinClass $h); rect=@($r.Left,$r.Top,$r.Right,$r.Bottom)}
    $result.ok=$true
  }
  'force' {
    $main=Get-MainWindow
    $h = if($req.hwnd){ [IntPtr][int64]$req.hwnd } else { [IntPtr][int64]$main.hwnd }
    $fg=[Win.W32]::GetForegroundWindow()
    $fgTid=[Win.W32]::GetWindowThreadProcessId($fg,[ref]([uint32]0))
    $myTid=[Win.W32]::GetCurrentThreadId()
    [void][Win.W32]::AttachThreadInput($myTid,$fgTid,$true)
    [void][Win.W32]::BringWindowToTop($h)
    [void][Win.W32]::ShowWindow($h,9)
    [void][Win.W32]::SetForegroundWindow($h)
    [void][Win.W32]::SetFocus($h)
    [void][Win.W32]::AttachThreadInput($myTid,$fgTid,$false)
    Start-Sleep -Milliseconds 350
    $result.hwnd=[int64]$h; $result.ok=$true
  }
  'clipset' {
    [System.Windows.Forms.Clipboard]::SetText($req.text)
    $result.ok=$true; $result.text=$req.text
  }
  'clipget' { $result.text=[System.Windows.Forms.Clipboard]::GetText(); $result.ok=$true }
  'focuschild' {
    $h=[IntPtr][int64]$req.hwnd
    $top=$h
    for($i=0;$i -lt 12;$i++){ $p=[Win.W32]::GetParent($top); if($p -eq [IntPtr]::Zero){break}; $top=$p }
    [void][Win.W32]::BringWindowToTop($top); [void][Win.W32]::ShowWindow($top,9)
    [void][Win.W32]::SetForegroundWindow($top)
    Start-Sleep -Milliseconds 250
    [void][Win.W32]::SetFocus($h)
    Start-Sleep -Milliseconds 150
    $result.hwnd=[int64]$h; $result.ok=$true
  }
  'acc' {
    $h=[IntPtr][int64]$req.hwnd
    $iid=[Guid]'618736E0-3C3D-11CF-810C-00AA00389B71'
    $obj=$null
    $hr=[MsA.Acc]::AccessibleObjectFromWindow($h, [uint32]4294967292, [ref]$iid, [ref]$obj)
    if($hr -ne 0 -or $obj -eq $null){ $result.error='no accessible'; $result.hr=$hr }
    else {
      $rows=New-Object System.Collections.ArrayList
      $cnt=0; try{ $cnt=[int]$obj.accChildCount }catch{}
      [void]$rows.Add([pscustomobject]@{n=-1; name='(root)'; role=''; value=''; kids=$cnt})
      for($i=1;$i -le $cnt;$i++){
        try{
          [void]$rows.Add([pscustomobject]@{
            n=$i;
            name=$obj.accName($i);
            role=$obj.accRole($i);
            value=$obj.accValue($i);
            state=$(try{ $obj.accState($i) }catch{ 0 });
            left=$(try{ $obj.accLocation(0,0,0,0) }catch{ '' })
          })
        }catch{}
      }
      $result.acc=@($rows); $result.ok=$true
    }
  }
  'accall' {
    $main=Get-MainWindow
    $scope = if($req.hwnd){ [IntPtr][int64]$req.hwnd } else { [IntPtr][int64]$main.hwnd }
    $iid=[Guid]'618736E0-3C3D-11CF-810C-00AA00389B71'
    $rows=New-Object System.Collections.ArrayList
    foreach($c in (Get-ChildList $scope)){
      if(-not $c.visible){ continue }
      try{
        $obj=$null
        $hr=[MsA.Acc]::AccessibleObjectFromWindow([IntPtr][int64]$c.hwnd, [uint32]4294967292, [ref]$iid, [ref]$obj)
        if($hr -ne 0 -or $obj -eq $null){ continue }
        $cnt=[int]$obj.accChildCount
        if($cnt -gt 0){
          for($i=1;$i -le [Math]::Min($cnt,40);$i++){
            $nm=''; $vl=''
            try{ $nm=[string]$obj.accName($i) }catch{}
            try{ $vl=[string]$obj.accValue($i) }catch{}
            if($nm -ne '' -or $vl -ne ''){
              [void]$rows.Add([pscustomobject]@{hwnd=[int64]$c.hwnd; cls=$c.cls; i=$i; name=$nm; value=$vl})
            }
          }
        } else {
          $nm=''; $vl=''
          try{ $nm=[string]$obj.accName(0) }catch{}
          try{ $vl=[string]$obj.accValue(0) }catch{}
          if($nm -ne '' -or $vl -ne ''){ [void]$rows.Add([pscustomobject]@{hwnd=[int64]$c.hwnd; cls=$c.cls; i=0; name=$nm; value=$vl}) }
        }
      }catch{}
    }
    $result.accall=@($rows); $result.ok=$true
  }
  'clickpoint' {
    $pt = New-Object Win.W32+POINT; $pt.X=[int]$req.x; $pt.Y=[int]$req.y
    $h = [Win.W32]::WindowFromPoint($pt)
    $main=Get-MainWindow
    $result.hit = @{hwnd=[int64]$h; cls=(Get-WinClass $h); text=(Get-WinText $h)}
    $cli = New-Object Win.W32+POINT; $cli.X=[int]$req.x; $cli.Y=[int]$req.y
    [void][Win.W32]::ScreenToClient($h, [ref]$cli)
    $lp = (($cli.Y -band 0xFFFF) -shl 16) -bor ($cli.X -band 0xFFFF)
    [void][Win.W32]::PostMessageW($h, 0x0200, [IntPtr]0, [IntPtr][int64]$lp)
    Start-Sleep -Milliseconds 80
    [void][Win.W32]::PostMessageW($h, 0x0201, [IntPtr]1, [IntPtr][int64]$lp)
    Start-Sleep -Milliseconds 80
    [void][Win.W32]::PostMessageW($h, 0x0202, [IntPtr]0, [IntPtr][int64]$lp)
    $result.client = @($cli.X, $cli.Y)
    $result.ok=$true
  }
  'findpoint' {
    $pt = New-Object Win.W32+POINT; $pt.X=[int]$req.x; $pt.Y=[int]$req.y
    $h = [Win.W32]::WindowFromPoint($pt)
    $result.hit = @{hwnd=[int64]$h; cls=(Get-WinClass $h); text=(Get-WinText $h)}
    $result.ok=$true
  }
  'clickclient' {
    $root=[IntPtr][int64]$req.hwnd
    $cur=$root
    $cp = New-Object Win.W32+POINT; $cp.X=[int]$req.x; $cp.Y=[int]$req.y
    [void][Win.W32]::ScreenToClient($root, [ref]$cp)
    $chain=New-Object System.Collections.ArrayList
    for($i=0;$i -lt 14;$i++){
      $ch=[Win.W32]::ChildWindowFromPointEx($cur, $cp, 0)
      if($ch -eq [IntPtr]::Zero){ break }
      if($ch -eq $cur){ break }
      $sp = New-Object Win.W32+POINT; $sp.X=$cp.X; $sp.Y=$cp.Y
      [void][Win.W32]::ClientToScreen($cur, [ref]$sp)
      [void][Win.W32]::ScreenToClient($ch, [ref]$sp)
      [void]$chain.Add([pscustomobject]@{hwnd=[int64]$ch; cls=(Get-WinClass $ch)})
      $cur=$ch; $cp=$sp
    }
    $lp = (($cp.Y -band 0xFFFF) -shl 16) -bor ($cp.X -band 0xFFFF)
    [void][Win.W32]::PostMessageW($cur, 0x0201, [IntPtr]1, [IntPtr][int64]$lp)
    Start-Sleep -Milliseconds 70
    [void][Win.W32]::PostMessageW($cur, 0x0202, [IntPtr]0, [IntPtr][int64]$lp)
    $result.target=@{hwnd=[int64]$cur; cls=(Get-WinClass $cur); client=@($cp.X,$cp.Y)}
    $result.chain=@($chain)
    $result.ok=$true
  }
  'screens' {
    $list=New-Object System.Collections.ArrayList
    try{
      Add-Type -AssemblyName System.Windows.Forms
      foreach($sc in [System.Windows.Forms.Screen]::AllScreens){
        [void]$list.Add([pscustomobject]@{
          device=$sc.DeviceName; primary=$sc.Primary;
          x=$sc.Bounds.X; y=$sc.Bounds.Y; w=$sc.Bounds.Width; h=$sc.Bounds.Height;
          wx=$sc.WorkingArea.X; wy=$sc.WorkingArea.Y; ww=$sc.WorkingArea.Width; wh=$sc.WorkingArea.Height
        })
      }
      $result.ok=$true
    }catch{ $result.error=$_.Exception.Message }
    $result.screens=@($list)
  }
  'placewin' {
    $h=[IntPtr][int64]$req.hwnd
    [void][Win.W32]::ShowWindow($h, 9)
    Start-Sleep -Milliseconds 200
    [void][Win.W32]::SetWindowPos($h, [IntPtr]::Zero, [int]$req.x, [int]$req.y, [int]$req.w, [int]$req.h, 0x0054)
    Start-Sleep -Milliseconds 350
    $r=New-Object Win.W32+RECT; [void][Win.W32]::GetWindowRect($h,[ref]$r)
    $result.rect=@($r.Left,$r.Top,$r.Right,$r.Bottom)
    $result.ok=$true
  }
  'shiftclick' {
    $pt = New-Object Win.W32+POINT; $pt.X=[int]$req.x; $pt.Y=[int]$req.y
    $h = [Win.W32]::WindowFromPoint($pt)
    $cli = New-Object Win.W32+POINT; $cli.X=[int]$req.x; $cli.Y=[int]$req.y
    [void][Win.W32]::ScreenToClient($h, [ref]$cli)
    $lp = (($cli.Y -band 0xFFFF) -shl 16) -bor ($cli.X -band 0xFFFF)
    $VK_SHIFT = 0x10
    # press shift
    if(-not $req.noshift){ [Win.W32]::keybd_event([byte]$VK_SHIFT,0,0,[IntPtr]::Zero); Start-Sleep -Milliseconds 60 }
    [void][Win.W32]::PostMessageW($h, 0x0200, [IntPtr]0, [IntPtr][int64]$lp)
    Start-Sleep -Milliseconds 90
    [void][Win.W32]::PostMessageW($h, 0x0201, [IntPtr]1, [IntPtr][int64]$lp)
    Start-Sleep -Milliseconds 90
    [void][Win.W32]::PostMessageW($h, 0x0202, [IntPtr]0, [IntPtr][int64]$lp)
    Start-Sleep -Milliseconds 60
    if(-not $req.noshift){ [Win.W32]::keybd_event([byte]$VK_SHIFT,0,2,[IntPtr]::Zero) }
    $result.hit = @{hwnd=[int64]$h; cls=(Get-WinClass $h)}
    $result.client = @($cli.X, $cli.Y)
    $result.ok=$true
  }
  'realclick' {
    $old = New-Object Win.W32+POINT
    [void][Win.W32]::GetCursorPos([ref]$old)
    [void][Win.W32]::SetCursorPos([int]$req.x, [int]$req.y)
    Start-Sleep -Milliseconds 120
    $n = if($req.times){ [int]$req.times } else { 1 }
    for($i=0;$i -lt $n;$i++){
      [Win.W32]::mouse_event(0x0002,0,0,0,[IntPtr]::Zero)
      Start-Sleep -Milliseconds 40
      [Win.W32]::mouse_event(0x0004,0,0,0,[IntPtr]::Zero)
      Start-Sleep -Milliseconds 60
    }
    if(-not $req.keep){ Start-Sleep -Milliseconds 150; [void][Win.W32]::SetCursorPos($old.X, $old.Y) }
    $result.ok=$true
    $result.moved=@($old.X,$old.Y)
  }
  'cursor' {
    $old = New-Object Win.W32+POINT
    [void][Win.W32]::GetCursorPos([ref]$old)
    if($req.x -ne $null){ [void][Win.W32]::SetCursorPos([int]$req.x, [int]$req.y) }
    $result.pos=@($old.X,$old.Y); $result.ok=$true
  }
  'tree' {
    $h=[IntPtr][int64]$req.hwnd
    $TVM_GETNEXTITEM=0x110A; $TVM_SELECTITEM=0x110B
    $TVGN_ROOT=0; $TVGN_NEXT=1; $TVGN_CHILD=4; $TVGN_CARET=9
    $node=[IntPtr]::Zero
    switch($req.op){
      'caret'  { $node=[Win.W32]::SendMessageW($h,$TVM_GETNEXTITEM,[IntPtr]$TVGN_CARET,[IntPtr]::Zero) }
      'root'   { $node=[Win.W32]::SendMessageW($h,$TVM_GETNEXTITEM,[IntPtr]$TVGN_ROOT,[IntPtr]::Zero) }
      'child'  { $node=[Win.W32]::SendMessageW($h,$TVM_GETNEXTITEM,[IntPtr]$TVGN_CHILD,[IntPtr][int64]$req.node) }
      'next'   { $node=[Win.W32]::SendMessageW($h,$TVM_GETNEXTITEM,[IntPtr]$TVGN_NEXT,[IntPtr][int64]$req.node) }
      'select' { [void][Win.W32]::SendMessageW($h,$TVM_SELECTITEM,[IntPtr]$TVGN_CARET,[IntPtr][int64]$req.node); $node=[IntPtr][int64]$req.node }
    }
    $result.node=[int64]$node
    $result.ok=$true
  }
  'treeseltext' {
    # select the node and report its text (used to walk the folder tree)
    $h=[IntPtr][int64]$req.hwnd
    $TVM_SELECTITEM=0x110B; $TVGN_CARET=9
    [void][Win.W32]::SendMessageW($h,$TVM_SELECTITEM,[IntPtr]$TVGN_CARET,[IntPtr][int64]$req.node)
    $result.ok=$true
  }
  default { $result.error="unknown cmd: $cmd" }
}
} catch { $result.ok=$false; $result.error=$_.Exception.Message; $result.trace=$_.ScriptStackTrace }
[System.IO.File]::WriteAllText($OutFile, ($result | ConvertTo-Json -Depth 8 -Compress), (New-Object System.Text.UTF8Encoding($false)))
Write-Output 'OK'
