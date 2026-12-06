import { api } from '../services/api';
import type { FanChannel, FanCurve } from '../types';

interface Props {
  fan: FanChannel;
  curves: FanCurve[];
  onRefresh: () => void;
}

export default function FanCardEdit({ fan, curves, onRefresh }: Props) {
  return (
    <div className="border-t border-surface-3 pt-3 space-y-2 text-xs">
      <input defaultValue={fan.name} placeholder="Fan name"
        onBlur={async (e) => { await api.fans.update(fan.id, { name: e.target.value } as Partial<FanChannel>); onRefresh(); }}
        className="w-full bg-surface-2 border border-surface-3 rounded px-2 py-1" />
      <div className="grid grid-cols-2 gap-2">
        <label className="space-y-1">
          <span className="text-gray-400">Min PWM %</span>
          <input type="number" min={0} max={100} defaultValue={fan.min_pwm_pct}
            onBlur={async (e) => { await api.fans.update(fan.id, { min_pwm_pct: Number(e.target.value) } as Partial<FanChannel>); onRefresh(); }}
            className="w-full bg-surface-2 border border-surface-3 rounded px-2 py-1" />
        </label>
        <label className="space-y-1">
          <span className="text-gray-400">Max PWM %</span>
          <input type="number" min={0} max={100} defaultValue={fan.max_pwm_pct}
            onBlur={async (e) => { await api.fans.update(fan.id, { max_pwm_pct: Number(e.target.value) } as Partial<FanChannel>); onRefresh(); }}
            className="w-full bg-surface-2 border border-surface-3 rounded px-2 py-1" />
        </label>
      </div>
      <label className="space-y-1 block">
        <span className="text-gray-400">Fan Curve</span>
        <select value={fan.curve_id ?? ''}
          onChange={async (e) => { await api.fans.update(fan.id, { curve_id: e.target.value || null } as Partial<FanChannel>); onRefresh(); }}
          className="w-full bg-surface-2 border border-surface-3 rounded px-2 py-1">
          <option value="">None</option>
          {curves.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
      </label>
    </div>
  );
}