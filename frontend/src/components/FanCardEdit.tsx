import { useState } from 'react';
import { api } from '../services/api';
import type { FanChannel } from '../types';

interface Props {
  fan: FanChannel;
  tachOptions: string[];
  onChanged: () => void;
  onError: (msg: string) => void;
}

export default function FanCardEdit({ fan, tachOptions, onChanged, onError }: Props) {
  const [name, setName] = useState(fan.name);
  const [minPwm, setMinPwm] = useState(fan.min_pwm_pct);
  const [maxPwm, setMaxPwm] = useState(fan.max_pwm_pct);
  const [disabled, setDisabled] = useState(fan.classification === 'disabled');
  const [hub, setHub] = useState(!!fan.uses_hub);
  const [hubCount, setHubCount] = useState(fan.hub_fan_count || 2);
  const [tach, setTach] = useState(fan.rpm_attr ?? '');
  const tachChoices = Array.from(new Set([...(fan.rpm_attr ? [fan.rpm_attr] : []), ...tachOptions])).sort();
  const [busy, setBusy] = useState(false);

  const save = async () => {
    setBusy(true);
    try {
      await api.fans.update(fan.id, {
        name, min_pwm_pct: minPwm, max_pwm_pct: maxPwm,
        uses_hub: hub, hub_fan_count: hub ? hubCount : 0,
        rpm_attr: tach || null,
        connected: !disabled,
        classification: disabled ? 'disabled'
          : fan.classification === 'disabled' ? (tach ? 'unverified' : 'controllable_no_rpm')
          : fan.classification,
      });
      onChanged();
    } catch (e) { onError((e as Error).message); }
    finally { setBusy(false); }
  };

  return (
    <div className="border-t border-surface-3 pt-3 space-y-2 text-xs">
      <label className="block space-y-1">
        <span className="text-gray-400">Name</span>
        <input value={name} onChange={e => setName(e.target.value)} placeholder="e.g. CPU cooler"
          className="w-full bg-surface-2 border border-surface-3 rounded px-2 py-1" />
      </label>
      <div className="grid grid-cols-2 gap-2">
        <label className="space-y-1">
          <span className="text-gray-400">Min PWM %</span>
          <input type="number" min={0} max={100} value={minPwm} onChange={e => setMinPwm(Number(e.target.value))}
            className="w-full bg-surface-2 border border-surface-3 rounded px-2 py-1" />
        </label>
        <label className="space-y-1">
          <span className="text-gray-400">Max PWM %</span>
          <input type="number" min={0} max={100} value={maxPwm} onChange={e => setMaxPwm(Number(e.target.value))}
            className="w-full bg-surface-2 border border-surface-3 rounded px-2 py-1" />
        </label>
      </div>
      {minPwm < 20 && <p className="text-warning">Below 20% some fans stall. Never set this low on the CPU fan.</p>}
      <label className="block space-y-1">
        <span className="text-gray-400">Speed reading (tach)</span>
        <select value={tach} onChange={e => setTach(e.target.value)}
          className="w-full bg-surface-2 border border-surface-3 rounded px-2 py-1">
          <option value="">None — this header reports no RPM</option>
          {tachChoices.map(t => <option key={t} value={t}>{t}</option>)}
        </select>
      </label>
      <div className="flex items-center gap-2">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={hub} onChange={e => setHub(e.target.checked)} />
          <span className="text-gray-400">Fan hub / splitter on this header</span>
        </label>
        {hub && (
          <label className="flex items-center gap-1 ml-auto">
            <input type="number" min={1} max={32} value={hubCount} onChange={e => setHubCount(Number(e.target.value))}
              className="w-14 bg-surface-2 border border-surface-3 rounded px-2 py-0.5" />
            <span className="text-gray-400">fans</span>
          </label>
        )}
      </div>
      {hub && !tach && <p className="text-gray-500">Many hubs don't pass a speed signal back — that's fine; the fans still follow this header's speed.</p>}
      <label className="flex items-center gap-2">
        <input type="checkbox" checked={disabled} onChange={e => setDisabled(e.target.checked)} />
        <span className="text-gray-400">Nothing connected — skip this header in profiles</span>
      </label>
      <button onClick={save} disabled={busy}
        className="bg-accent hover:bg-accent-hover text-white px-3 py-1 rounded disabled:opacity-50">
        {busy ? 'Saving…' : 'Save'}
      </button>
    </div>
  );
}
