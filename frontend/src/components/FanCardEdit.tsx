import { useState } from 'react';
import { api } from '../services/api';
import type { FanChannel } from '../types';

interface Props {
  fan: FanChannel;
  onChanged: () => void;
  onError: (msg: string) => void;
}

export default function FanCardEdit({ fan, onChanged, onError }: Props) {
  const [name, setName] = useState(fan.name);
  const [minPwm, setMinPwm] = useState(fan.min_pwm_pct);
  const [maxPwm, setMaxPwm] = useState(fan.max_pwm_pct);
  const [disabled, setDisabled] = useState(fan.classification === 'disabled');
  const [busy, setBusy] = useState(false);

  const save = async () => {
    setBusy(true);
    try {
      await api.fans.update(fan.id, {
        name, min_pwm_pct: minPwm, max_pwm_pct: maxPwm,
        classification: disabled ? 'disabled' : (fan.classification === 'disabled' ? 'unverified' : fan.classification),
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
