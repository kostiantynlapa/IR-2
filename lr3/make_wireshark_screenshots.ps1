# ПР-3. Автоматичні скріншоти Wireshark із готових файлів .pcap.
#
# Клацати нічого не треба: Wireshark приймає файл, фільтр відображення і
# номер кадру з командного рядка, тому кожен знімок це запуск, очікування
# вікна, знімок його прямокутника і закриття.
#
# Знімається саме вікно Wireshark, а не весь екран, щоб на зображення не
# потрапило нічого стороннього.
#
# Запуск із теки lr3:
#   powershell -ExecutionPolicy Bypass -File make_wireshark_screenshots.ps1
#
# Студент: Лапа Костянтин, гр. ТВ-22

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

$WS = 'C:\Program Files\Wireshark\Wireshark.exe'
$HERE = Split-Path -Parent $MyInvocation.MyCommand.Path
$SCREENS = Join-Path $HERE 'screens'
if (-not (Test-Path $SCREENS)) { New-Item -ItemType Directory $SCREENS | Out-Null }

Add-Type @"
using System;
using System.Runtime.InteropServices;
public class Win {
  [StructLayout(LayoutKind.Sequential)] public struct RECT {
    public int Left, Top, Right, Bottom;
  }
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int n);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
[void][Win]::SetProcessDPIAware()

# Перелік знімків: файл, фільтр відображення, кадр для виділення, підпис
$SHOTS = @(
  @{ n='11_tcp_handshake.png';    f='task1\out\http_min_post_131.pcap';
     y='tcp.flags.syn==1';  g=0; d=$null
     c='рукостискання TCP перед запитом HTTP' },
  @{ n='12_http_full_exchange.png'; f='task1\out\http_min_post_131.pcap';
     y='';                  g=4; d=$null
     c='повний обмін HTTP: 10 кадрів на 131 Б корисних даних' },
  @{ n='13_coap_put.png';         f='task1\out\coap_put_131.pcap';
     y='coap';              g=1; d=$null
     c='CoAP PUT: дві датаграми без встановлення зʼєднання' },
  @{ n='14_coap_block1.png';      f='task1\out\coap_put_8192.pcap';
     y='coap';              g=1; d=$null
     c='блокова передача CoAP: вісім блоків Block1' },
  @{ n='15_coap_retransmit.png';  f='task1\out\public_coap_coap_me.pcap';
     y='coap';              g=1; d=$null
     c='повторні передачі CON до coap.me без відповіді' },
  @{ n='21_mqtt_qos0.png';        f='task2\out\mqtt_loss0_q0.pcap';
     y='mqtt';              g=0; d='tcp.port==1883,mqtt'
     c='QoS 0: самі лише PUBLISH' },
  @{ n='22_mqtt_qos1.png';        f='task2\out\mqtt_loss0_q1.pcap';
     y='mqtt';              g=0; d='tcp.port==1883,mqtt'
     c='QoS 1: пари PUBLISH і PUBACK' },
  @{ n='23_mqtt_qos2.png';        f='task2\out\mqtt_loss0_q2.pcap';
     y='mqtt';              g=0; d='tcp.port==1883,mqtt'
     c='QoS 2: PUBLISH, PUBREC, PUBREL, PUBCOMP' },
  @{ n='24_mqtt_dup.png';         f='task2\out\mqtt_ackloss_q1.pcap';
     y='mqtt.dupflag==1';   g=0; d='tcp.port==1883,mqtt'
     c='повторні PUBLISH із прапорцем DUP після перепідключення' }
)

function Save-Shot {
  param($Shot)

  $pcap = Join-Path $HERE $Shot.f
  if (-not (Test-Path $pcap)) { throw "немає файлу $pcap" }

  $args = @('-r', $pcap)
  if ($Shot.y) { $args += @('-Y', $Shot.y) }
  if ($Shot.d) { $args += @('-d', $Shot.d) }
  if ($Shot.g -gt 0) { $args += @('-g', $Shot.g) }

  $proc = Start-Process $WS -ArgumentList $args -PassThru
  try {
    # чекаємо, поки зʼявиться головне вікно
    $deadline = (Get-Date).AddSeconds(40)
    do {
      Start-Sleep -Milliseconds 500
      $proc.Refresh()
      $h = $proc.MainWindowHandle
    } while ($h -eq [IntPtr]::Zero -and (Get-Date) -lt $deadline)
    if ($h -eq [IntPtr]::Zero) { throw "вікно Wireshark не зʼявилося" }

    [void][Win]::ShowWindow($h, 3)          # SW_MAXIMIZE
    [void][Win]::SetForegroundWindow($h)
    Start-Sleep -Seconds 4                  # час на розбір файлу і промальовку

    $r = New-Object Win+RECT
    [void][Win]::GetWindowRect($h, [ref]$r)
    $w = $r.Right - $r.Left
    $hh = $r.Bottom - $r.Top
    if ($w -le 0 -or $hh -le 0) { throw "порожній прямокутник вікна" }

    $bmp = New-Object System.Drawing.Bitmap $w, $hh
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($r.Left, $r.Top, 0, 0, (New-Object System.Drawing.Size $w, $hh))
    $out = Join-Path $SCREENS $Shot.n
    $bmp.Save($out, [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose(); $bmp.Dispose()
    "{0,-28} {1,5}x{2,-5} {3,8} Б   {4}" -f $Shot.n, $w, $hh, (Get-Item $out).Length, $Shot.c
  }
  finally {
    if (-not $proc.HasExited) { $proc.Kill(); [void]$proc.WaitForExit(5000) }
  }
}

$only = $args            # необовʼязковий фільтр за початком імені знімка
foreach ($s in $SHOTS) {
  if ($only.Count -gt 0 -and -not ($only | Where-Object { $s.n.StartsWith($_) })) { continue }
  Save-Shot $s
}
"Готово, знімки в $SCREENS"
