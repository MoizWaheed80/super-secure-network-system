# Passes RADIUS messages between the router and our server. It runs by itself from Windows start (task "Super Radius relay").
param([string]$Router = '192.0.2.1', [Parameter(Mandatory = $true)][string]$Server, [string]$Pc = '198.51.100.100', [string]$Bind = '0.0.0.0', [int[]]$Ports = @(1812, 1813), [int]$Shift = 0)
$ErrorActionPreference = 'Stop'
# Kept to C# 5, the version inside Windows PowerShell 5.1.
Add-Type -TypeDefinition @'
using System; using System.Collections.Generic; using System.Net; using System.Net.Sockets; using System.Threading;
public class SuperRadiusRelay {
  class Way { public Socket S; public DateTime Used; }
  readonly Socket front; readonly IPEndPoint server; readonly HashSet<string> allowed; readonly Dictionary<string, Way> ways = new Dictionary<string, Way>();
  static Socket Open() {
    Socket s = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, ProtocolType.Udp); s.ReceiveBufferSize = 4 * 1024 * 1024;
    // Windows otherwise breaks the next receive when an earlier message found nobody listening.
    if (Environment.OSVersion.Platform == PlatformID.Win32NT) s.IOControl(-1744830452, new byte[] { 0, 0, 0, 0 }, null);
    return s;
  }
  public SuperRadiusRelay(string bind, int port, string to, int toPort, string[] from) {
    server = new IPEndPoint(IPAddress.Parse(to), toPort); allowed = new HashSet<string>(from);
    front = Open(); front.Bind(new IPEndPoint(IPAddress.Parse(bind), port));
    Thread t = new Thread(Forward); t.IsBackground = true; t.Start();
  }
  void Forward() {
    byte[] b = new byte[4096];
    while (true) {
      try {
        EndPoint who = new IPEndPoint(IPAddress.Any, 0); int n = front.ReceiveFrom(b, ref who);
        if (!allowed.Contains(((IPEndPoint)who).Address.ToString())) continue;
        Way w; string key = who.ToString();
        lock (ways) {
          if (!ways.TryGetValue(key, out w)) {
            w = new Way(); w.S = Open(); w.S.Connect(server); w.S.ReceiveTimeout = 5000; w.Used = DateTime.UtcNow; ways[key] = w;
            Way mine = w; EndPoint back = who; Thread t = new Thread(delegate() { Return(mine, back, key); }, 262144); t.IsBackground = true; t.Start();
          }
          w.Used = DateTime.UtcNow; w.S.Send(b, n, SocketFlags.None);
        }
      } catch (SocketException) { Thread.Sleep(5); }
    }
  }
  void Return(Way w, EndPoint back, string key) {
    byte[] b = new byte[4096];
    while (true) {
      try { int n = w.S.Receive(b); front.SendTo(b, n, SocketFlags.None, back); }
      catch (SocketException e) { if (e.SocketErrorCode != SocketError.TimedOut) Thread.Sleep(50); }
      lock (ways) { if ((DateTime.UtcNow - w.Used).TotalSeconds > 120) { ways.Remove(key); w.S.Close(); return; } }
    }
  }
}
'@
$Relays = foreach ($Port in $Ports) { New-Object SuperRadiusRelay $Bind, ($Port + $Shift), $Server, $Port, (@($Router, $Pc)) }
while ($Relays) { Start-Sleep 3600 }
