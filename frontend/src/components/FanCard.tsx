import { useEffect, useState } from 'react';
import { api } from '../services/api';
import type { ControlMode, FanChannel, FanCurve, HeaderInsight } from '../types';
import FanCardEdit from './FanCardEdit';
import { InsightBadges, InsightDetails } from './HeaderInsight';

interface Props {
  fan: FanChannel;
  curves: FanCurve[];
  insight?: HeaderInsight;
  tachOptions: string[];
  locked: string | null;          // reason the card can't change things (emergency, identifying)
  onChanged: () => void;
  onIdentify: (fan: FanChannel) => void;
  onError: (msg: string) => void;
}

const CLASS_MAP: Record<string, { label: string; cls: string }> = {
  detected_rpm: { label: 'RPM Active', cls: 'bg-success/20 text-success' },
  user_confirmed: { label: 'Confirmed', cls: 'bg-success/20 text-success' },
  controllable_no_rpm: { label: 'No RPM Feed', cls: 'bg-warning/20 text-warning' },
  unverified: { label: 'Unverified', cls: 'bg-gray-500/20 text-gray-400' },
  disabled: { label: 'Disabled', cls: 'bg-gray-500/20 text-gray-500' },
  monitor_only: { label: 'Monitor', cls: 'bg-accent/20 text-accent' },
};

// pwmN_enable as reported by the chip -- shows who is really driving the fan.
const ENABLE_LABEL: Record<number, string> = {
  0: 'full speed (manual 100%)', 1: 'FanManager', 2: 'BIOS (thermal cruise)', 3: 'BIOS (speed cruise)',
  4: 'BIOS (SmartFan III)', 5: 'BIOS (SmartFan IV)',
};

const CURVE_STATUS: Record<string, { label: string; cls: string }> = {
  fallback_sources: { label: 'curve sensors missing — using CPU temp', cls: 'text-warning' },
  failsafe_no_temps: { label: 'NO TEMPERATURE — fail-safe full speed', cls: 'text-danger' },
  over_temp: { label: 'over temperature — full speed', cls: 'text-danger' },
};

export default function FanCard({ fan, curves, insight, tachOptions, locked, onChanged, onIdentify, onError }: Props) {
  const [pwm, setPwm] = useState(fan.manual_pwm_pct ?? fan.current_pwm_pct ?? 50);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);

  // Follow the server's set-point unless the user is mid-edit.
  useEffect(() => {
    if (!dirty) setPwm(fan.manual_pwm_pct ?? fan.current_pwm_pct ?? 50);
  }, [fan.manual_pwm_pct, fan.current_pwm_pct, dirty]);

  const cls = CLASS_MAP[fan.classification] ?? CLASS_MAP.unverified;
  const hasName = !!fan.name && fan.name !== fan.pwm_attr && !fan.name.toLowerCase().startsWith('header ');
  const displayName = hasName ? fan.name : (insight?.suggested_name ?? `Header ${fan.pwm_attr.replace('pwm', '')}`);
  const curve = curves.find(c => c.id === fan.curve_id);
  const curveStatus = fan.control_mode === 'curve' && fan.curve_status ? CURVE_STATUS[fan.curve_status] : undefined;

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try { await fn(); setDirty(false); onChanged(); }
    catch (e) { onError((e as Error).message); }
    finally { setBusy(false); }
  };

  const changeMode = (mode: ControlMode) => run(() =>
    mode === 'manual' ? api.fans.setMode(fan.id, 'manual', { pwm_pct: Math.round(pwm) })
      : api.fans.setMode(fan.id, mode));

  return (
    <div className="bg-surface-1 border border-surface-3 rounded-lg p-4 space-y-3">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className={`font-semibold text-sm truncate ${hasName ? '' : 'italic text-gray-300'}`}
            title={hasName ? undefined : 'Suggested name — not saved yet'}>{displayName}</h3>
          <p className="text-xs text-gray-500">{fan.pwm_attr}{fan.rpm_attr ? ` · tach ${fan.rpm_attr}` : ' · no tach'}</p>
        </div>
        <span className={`text-xs px-2 py-0.5 rounded shrink-0 ${cls.cls}`}>{cls.label}</span>
      </div>

      {insight && <InsightBadges insight={insight} />}

      <div className="flex items-center justify-between text-sm">
        <div className="flex items-center gap-2">
          <FanIcon spinning={!!(fan.current_rpm && fan.current_rpm > 0)} />
          {fan.rpm_attr
            ? <span>{fan.current_rpm ?? '--'} RPM</span>
            : <span className="text-gray-400">No RPM feedback</span>}
          {fan.uses_hub && (
            <span className="text-xs bg-surface-2 px-1.5 py-0.5 rounded"
              title="Fans on a hub share this header's speed setting">Hub ×{fan.hub_fan_count || '?'}</span>
          )}
        </div>
        <span className="text-xs text-gray-400">
          {fan.current_pwm_pct != null ? `${fan.current_pwm_pct.toFixed(0)}%` : '--'}
          {fan.pwm_enable != null && <> · {ENABLE_LABEL[fan.pwm_enable] ?? `mode ${fan.pwm_enable}`}</>}
        </span>
      </div>

      {/* Mode selector */}
      <div className="grid grid-cols-3 gap-1 bg-surface-2 rounded p-1 text-xs">
        {(['auto', 'manual', 'curve'] as ControlMode[]).map(m => (
          <button key={m} disabled={busy || !!locked}
            onClick={() => m !== fan.control_mode && changeMode(m)}
            className={`py-1 rounded capitalize ${fan.control_mode === m ? 'bg-accent text-white' : 'text-gray-300 hover:bg-surface-3'} disabled:opacity-60`}>
            {m === 'auto' ? 'BIOS auto' : m}
          </button>
        ))}
      </div>

      {fan.control_mode === 'manual' && (
        <div className="space-y-2">
          <div className="flex justify-between text-xs text-gray-400">
            <span>Fixed speed (min {fan.min_pwm_pct}%)</span><span>{Math.round(pwm)}%</span>
          </div>
          <input type="range" min={fan.min_pwm_pct} max={fan.max_pwm_pct} step={1} value={pwm}
            disabled={busy || !!locked}
            onChange={e => { setPwm(Number(e.target.value)); setDirty(true); }}
            style={{ '--pct': `${pwm}%` } as React.CSSProperties} />
          {dirty && (
            <div className="flex gap-2">
              <button onClick={() => run(() => api.fans.setPwm(fan.id, Math.round(pwm)))} disabled={busy}
                className="bg-accent hover:bg-accent-hover text-white text-xs px-3 py-1 rounded">
                {busy ? '…' : 'Apply'}
              </button>
              <button onClick={() => { setDirty(false); }} className="text-xs text-gray-400 px-2">Reset</button>
            </div>
          )}
        </div>
      )}

      {fan.control_mode === 'curve' && (
        <div className="text-xs space-y-1">
          <div className="flex items-center gap-2">
            <span className="text-gray-400">Curve</span>
            <select value={fan.curve_id ?? ''} disabled={busy || !!locked}
              onChange={e => run(() => api.fans.setMode(fan.id, 'curve', { curve_id: e.target.value }))}
              className="flex-1 bg-surface-2 border border-surface-3 rounded px-2 py-1">
              {curves.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </div>
          <div className="text-gray-400">
            {curve ? `Following ${curve.temp_sources.join(' / ') || 'CPU'}` : ''}
            {fan.curve_temp != null && ` · ${fan.curve_temp.toFixed(1)}°C`}
          </div>
          {curveStatus && <div className={curveStatus.cls}>{curveStatus.label}</div>}
        </div>
      )}

      {locked && <p className="text-xs text-warning">{locked}</p>}

      {insight && <InsightDetails insight={insight} />}

      <div className="flex items-center gap-3 text-xs pt-1">
        <button onClick={() => onIdentify(fan)} disabled={!!locked}
          className="text-accent hover:underline disabled:opacity-50">Identify…</button>
        <button onClick={() => setEditing(!editing)} className="ml-auto text-gray-400 hover:text-gray-200">
          {editing ? 'Close settings' : 'Settings'}
        </button>
      </div>

      {editing && <FanCardEdit fan={fan} tachOptions={tachOptions} onChanged={onChanged} onError={onError} />}
    </div>
  );
}

function FanIcon({ spinning }: { spinning: boolean }) {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.5" className={spinning ? 'fan-spin' : ''}
      style={{ color: spinning ? '#10b981' : '#6b7280' }}>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 1c0 4-3 7-3 7s3 3 3 7c0-4 3-7 3-7s-3-3-3-7z" />
      <path d="M1 12c4 0 7 3 7 3s3-3 7-3c-4 0-7-3-7-3s-3 3-7 3z" />
      <path d="M12 23c0-4 3-7 3-7s-3-3-3-7c0 4-3 7-3 7s3 3 3 7z" />
      <path d="M23 12c-4 0-7-3-7-3s-3 3-7 3c4 0 7 3 7 3s3-3 7-3z" />
    </svg>
  );
}
