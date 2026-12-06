import { useState } from 'react';
import { api } from '../services/api';
import type { FanChannel, FanCurve } from '../types';
import FanCardEdit from './FanCardEdit';

interface Props {
  fan: FanChannel;
  curves: FanCurve[];
  onRefresh: () => void;
}

const CLASS_MAP: Record<string, { label: string; cls: string }> = {
  detected_rpm: { label: 'RPM Active', cls: 'bg-success/20 text-success' },
  user_confirmed: { label: 'Confirmed', cls: 'bg-success/20 text-success' },
  controllable_no_rpm: { label: 'No RPM Feed', cls: 'bg-warning/20 text-warning' },
  unverified: { label: 'Unverified', cls: 'bg-gray-500/20 text-gray-400' },
  disabled: { label: 'Disabled', cls: 'bg-gray-500/20 text-gray-500' },
  monitor_only: { label: 'Monitor', cls: 'bg-accent/20 text-accent' },
};

export default function FanCard({ fan, curves, onRefresh }: Props) {
  const [pwm, setPwm] = useState(fan.current_pwm_pct ?? 0);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState(false);
  const cls = CLASS_MAP[fan.classification] ?? CLASS_MAP.unverified;
  const displayName = fan.name || fan.pwm_attr;

  const applyPwm = async () => {
    setSaving(true);
    try { await api.fans.setPwm(fan.id, pwm); } catch (e) { console.error(e); }
    setSaving(false); onRefresh();
  };
  const restoreAuto = async () => {
    setSaving(true);
    try { await api.fans.restore(fan.id); } catch (e) { console.error(e); }
    setSaving(false); onRefresh();
  };

  return (
    <div className="bg-surface-1 border border-surface-3 rounded-lg p-4 space-y-3">
      <div className="flex items-start justify-between">
        <div>
          <h3 className="font-semibold text-sm">{displayName}</h3>
          <p className="text-xs text-gray-400">{fan.controller_id.slice(0, 8)}.../{fan.pwm_attr}</p>
        </div>
        <span className={`text-xs px-2 py-0.5 rounded ${cls.cls}`}>{cls.label}</span>
      </div>

      <div className="flex items-center gap-2 text-sm">
        <FanIcon rpm={fan.current_rpm} spinning={!!(fan.current_rpm && fan.current_rpm > 0)} />
        {fan.has_rpm && fan.current_rpm !== null
          ? <span>{fan.current_rpm} RPM</span>
          : <span className="text-gray-400">No RPM feedback</span>}
        {fan.uses_hub && <span className="text-xs bg-surface-2 px-1.5 py-0.5 rounded">Hub ×{fan.hub_fan_count}</span>}
      </div>

      <div>
        <div className="flex justify-between text-xs text-gray-400 mb-1">
          <span>PWM</span><span>{fan.current_pwm_pct?.toFixed(1) ?? '--'}%</span>
        </div>
        <input type="range" min={0} max={100} step={1} value={pwm}
          onChange={e => setPwm(Number(e.target.value))}
          style={{ '--pct': `${pwm}%` } as React.CSSProperties}
          disabled={fan.control_mode === 'auto'} />
      </div>

      <div className="flex items-center gap-2">
        <select value={fan.control_mode}
          onChange={async (e) => {
            try { await api.fans.setMode(fan.id, e.target.value); } catch (err) { console.error(err); }
            onRefresh();
          }}
          className="bg-surface-2 border border-surface-3 rounded px-2 py-1 text-xs">
          <option value="auto">Auto</option>
          <option value="manual">Manual</option>
          <option value="curve">Curve</option>
        </select>
        {fan.control_mode !== 'auto' && (
          <>
            <button onClick={applyPwm} disabled={saving}
              className="bg-accent hover:bg-accent-hover text-white text-xs px-3 py-1 rounded">
              {saving ? '...' : 'Apply'}
            </button>
            <button onClick={restoreAuto} disabled={saving}
              className="text-xs text-gray-400 hover:text-white px-2 py-1 rounded border border-surface-3">
              Restore Auto
            </button>
          </>
        )}
        <button onClick={() => setEditing(!editing)}
          className="ml-auto text-xs text-gray-500 hover:text-gray-300">⚙</button>
      </div>

      {editing && <FanCardEdit fan={fan} curves={curves} onRefresh={onRefresh} />}
    </div>
  );
}

function FanIcon({ rpm, spinning }: { rpm: number | null; spinning: boolean }) {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.5" className={spinning ? 'fan-spin' : ''}
      style={{ color: rpm ? '#10b981' : '#6b7280' }}>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 1c0 4-3 7-3 7s3 3 3 7c0-4 3-7 3-7s-3-3-3-7z" />
      <path d="M1 12c4 0 7 3 7 3s3-3 7-3c-4 0-7-3-7-3s-3 3-7 3z" />
      <path d="M12 23c0-4 3-7 3-7s-3-3-3-7c0 4-3 7-3 7s3 3 3 7z" />
      <path d="M23 12c-4 0-7-3-7-3s-3 3-7 3c4 0 7 3 7 3s3-3 7-3z" />
    </svg>
  );
}