interface Props {
  type: 'emergency' | 'conflict';
  msg?: string;
}

export default function SafetyBanner({ type, msg }: Props) {
  if (type === 'emergency') {
    return (
      <div className="bg-danger/20 border border-danger/50 text-danger px-6 py-3 text-sm font-semibold text-center">
        🚨 EMERGENCY COOLING ACTIVE — All fans running at maximum speed
      </div>
    );
  }
  return (
    <div className="bg-warning/20 border border-warning/50 text-warning px-6 py-3 text-sm text-center">
      ⚠ Control conflict detected: {msg}. Disable other fan control software.
    </div>
  );
}