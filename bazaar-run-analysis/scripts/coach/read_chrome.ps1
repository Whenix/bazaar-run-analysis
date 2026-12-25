param([Parameter(Mandatory)][ValidatePattern('^runs(?:/(?:[A-Za-z0-9_:-]|%3A)+/review)?$')][string]$ApiPath)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,System.Windows.Forms
Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class CoachFocus { [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow(); }'
$scope = [System.Windows.Automation.TreeScope]::Descendants
$element = [System.Windows.Automation.AutomationElement]
$valuePattern = [System.Windows.Automation.ValuePattern]::Pattern
$addressKind = [System.Windows.Automation.PropertyCondition]::new($element::ClassNameProperty, 'OmniboxViewViews')
$docKind = [System.Windows.Automation.PropertyCondition]::new($element::ControlTypeProperty, [System.Windows.Automation.ControlType]::Document)
$target = 'https://bazaarplusplus.com/api/' + $ApiPath

function DocumentUrl($doc) {
    $value = $null
    if ($doc -and $doc.TryGetCurrentPattern($valuePattern, [ref]$value)) { return $value.Current.Value }
}

$browser = Get-Process chrome -ErrorAction SilentlyContinue | Where-Object {
    $_.MainWindowTitle -match 'BazaarPlusPlus|bazaarplusplus\.com'
} | Select-Object -First 1
if (!$browser) { exit 3 }

$window = $element::FromHandle($browser.MainWindowHandle)
$address = $window.FindFirst($scope, $addressKind)
$original = DocumentUrl ($window.FindFirst($scope, $docKind))
if (!$address -or ($original -ne $target -and $original -notmatch '^https://bazaarplusplus\.com/records(?:/[^/?#]+)?/?(?:[?#].*)?$')) { exit 3 }
$navigate = $target -ne $original
try {
    if ($navigate) {
        $address.SetFocus()
        if ([CoachFocus]::GetForegroundWindow() -ne $browser.MainWindowHandle -or !$address.Current.HasKeyboardFocus) {
            throw '未取得该 Chrome 标签页地址栏的焦点'
        }
        $value = $address.GetCurrentPattern($valuePattern)
        if (($value.Current.Value -replace '^https://','') -ne ($original -replace '^https://','')) { throw '当前标签页已切换' }
        $value.SetValue($target)
        if ([CoachFocus]::GetForegroundWindow() -ne $browser.MainWindowHandle -or !$address.Current.HasKeyboardFocus) {
            throw '地址栏焦点已切换'
        }
        [System.Windows.Forms.SendKeys]::SendWait('{ENTER}')
    }
    $deadline = [DateTime]::UtcNow.AddSeconds(18)
    do {
        Start-Sleep -Milliseconds 200
        $doc = $window.FindFirst($scope, $docKind)
        if ((DocumentUrl $doc) -ne $target) { continue }
        $pattern = $null
        if (!$doc.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$pattern)) { continue }
        $text = $pattern.DocumentRange.GetText(-1)
        $first = $text.IndexOf('{')
        $last = $text.LastIndexOf('}')
        if ($first -lt 0 -or $last -lt $first) { continue }
        try { $data = ConvertFrom-Json -InputObject $text.Substring($first,$last-$first+1) -AsHashtable } catch { continue }
        if ($data.Contains('error')) {
            if ($data.error.code -eq 'unauthorized') { exit 3 }
            throw ('站方返回错误 ' + $data.error.code)
        }
        if ($ApiPath -eq 'runs' -and $data.Contains('runs')) {
            $rows = @($data.runs | ForEach-Object { @{run_id=$_.run_id; ended_at_ms=$_.ended_at_ms} })
            ConvertTo-Json -Compress -Depth 5 -InputObject @{runs=$rows}
        } elseif ($data.Contains('c')) {
            ConvertTo-Json -Compress -Depth 15 -InputObject @{c=$data.c}
        } else { throw '未识别的站方响应' }
        return
    } while ([DateTime]::UtcNow -lt $deadline)
    throw '日常 Chrome 未显示指定评价数据'
} finally {
    if ($navigate -and (DocumentUrl ($window.FindFirst($scope, $docKind))) -eq $target) {
        $backKind = [System.Windows.Automation.PropertyCondition]::new($element::ClassNameProperty, 'BackForwardButton')
        $back = $window.FindAll($scope, $backKind) | Where-Object {$_.Current.Name -in '返回','Back'} | Select-Object -First 1
        if ($back -and $back.Current.IsEnabled) {
            $back.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
            $until = [DateTime]::UtcNow.AddSeconds(3)
            while ((DocumentUrl ($window.FindFirst($scope, $docKind))) -eq $target -and [DateTime]::UtcNow -lt $until) { Start-Sleep -Milliseconds 100 }
        }
    }
}
