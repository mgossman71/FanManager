interface Props {
  type: 'emergency' | 'conflict' | 'ctrl_down' | 'sensor' | 'no_cpu';
  msg?: string;
  auto?: boolean;
}

export default function SafetyBanner({ type, msg, auto }: Props) {
  if (type === 'emergency') {
    return (
      <div className="bg-danger/20 border-y border-danger/50 text-danger px-6 py-3 text-sm font-semibold text-center">
        🚨 EMERGENCY COOLING ACTIVE — all fans at 100%{msg ? ` (${msg})` : ''}.
        {auto ? ' Clears automatically when the CPU cools down.' : ' Use "End emergency" to release.'}
      </div>
    );
  }
  if (type === 'ctrl_down') {
    return (
      <div className="bg-danger/20 border-y border-danger/50 text-danger px-6 py-3 text-sm text-center">
        Control daemon unreachable — fans are under BIOS control. Check <code>systemctl status fanmanager-ctrl</code>.
      </div>
    );
  }
  if (type === 'no_cpu') {
    return (
      <div className="bg-warning/20 border-y border-warning/50 text-warning px-6 py-3 text-sm text-center">
        ⚠ No CPU temperature sensor found, so manual and curve control are disabled and fans stay under
        BIOS control. Load the CPU sensor driver (Intel: <code>modprobe coretemp</code>, AMD:{' '}
        <code>modprobe k10temp</code>), then reload this page.
      </div>
    );
  }
  if (type === 'sensor') {
    return (
      <div className="bg-warning/20 border-y border-warning/50 text-warning px-6 py-2 text-sm text-center">
        ⚠ Sensor problem: {msg}
      </div>
    );
  }
  return (
    <div className="bg-warning/20 border-y border-warning/50 text-warning px-6 py-3 text-sm text-center">
      ⚠ Control conflict detected: {msg}. Disable other fan control software.
    </div>
  );
}
