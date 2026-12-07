import { useEffect, useMemo, useState } from 'react';
import { api } from '../services/api';
import type { FanChannel, IdentifySession, RpmInput } from '../types';

interface Props {
  fan: FanChannel;
  rpms: RpmInput[];
  sessions: IdentifySession[];
  onClose: () => void;
  onError: (msg: string) => void;
}

const HIGH = 100;
const LOW = 20;
const RESPONSE_RPM = 150;   // a tach that moved more than this "responded"

type Phase = 'intro' | 'testing' | 'saving';

/**
 * Drive one PWM header high/low and watch which tach input follows. The
 * daemon auto-restores after 2 minutes no matter what happens here.
 */
export default function IdentifyWizard({ fan, rpms, sessions, onClose, onError }: Props) {
  const [phase, setPhase] = useState<Phase>('intro');
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [level, setLevel] = useState(HIGH);
  const [baseline, setBaseline] = useState<Record<string, number>>({});
  const [name, setName] = useState(fan.name && fan.name !== fan.pwm_attr ? fan.name : '');
  const [tach, setTach] = useState<string>('');
  const [tachTouched, setTachTouched] = useState(false);
  const [minPwm, setMinPwm] = useState(fan.min_pwm_pct);

  const ours = rpms.filter(r => r.controller_id === fan.controller_id);
  const session = sessions.find(s => s.session_id === sessionId);

  const deltas = useMemo(() => ours.map(r => ({
    ...r, base: baseline[r.attr] ?? null,
    delta: r.rpm != null && baseline[r.attr] != null ? r.rpm - baseline[r.attr] : 0,
  })), [ours, baseline]);
  const best = deltas.reduce<(typeof deltas)[number] | null>(
    (b, d) => Math.abs(d.delta) > RESPONSE_RPM && (!b || Math.abs(d.delta) > Math.abs(b.delta)) ? d : b, null);

  // Suggest the responding tach until the user picks one themselves.
  useEffect(() => {
    if (!tachTouched) setTach(best?.attr ?? '');
  }, [best?.attr, tachTouched]);

  // Session ended underneath us (timeout or emergency) -> close.
  useEffect(() => {
    if (phase === 'testing' && sessionId && !session) {
      const t = setTimeout(() => { onError('Identification ended (timed out or emergency) — fan restored.'); onClose(); }, 6000);
      return () => clearTimeout(t);
    }
  }, [phase, sessionId, session, sessions, onClose, onError]);

  const start = async () => {
    const base: Record<string, number> = {};
    ours.forEach(r => { if (r.rpm != null) base[r.attr] = r.rpm; });
    setBaseline(base);
    try {
      const r = await api.fans.identifyStart(fan.id, HIGH);
      setSessionId(r.session_id); setLevel(HIGH); setPhase('testing');
    } catch (e) { onError((e as Error).message); }
  };

  const toggle = async () => {
    if (!sessionId) return;
    const next = level === HIGH ? LOW : HIGH;
    try { await api.fans.identifySweep(fan.id, sessionId, next); setLevel(next); }
    catch (e) { onError((e as Error).message); }
  };

  const cancel = async () => {
    if (sessionId) { try { await api.fans.identifyCancel(fan.id, sessionId); } catch { /* restored anyway */ } }
    onClose();
  };

  const confirm = async (nothingConnected: boolean) => {
    if (!sessionId) return;
    setPhase('saving');
    try {
      await api.fans.identifyConfirm(fan.id, {
        session_id: sessionId,
        name: nothingConnected ? (name || `Header ${fan.pwm_attr.replace('pwm', '')} (empty)`) : (name || fan.pwm_attr),
        rpm_attr: nothingConnected ? null : (tach || null),
        min_pwm_pct: minPwm,
        classification: nothingConnected ? 'disabled' : (tach ? 'user_confirmed' : 'controllable_no_rpm'),
        connected: !nothingConnected,
      });
      onClose();
    } catch (e) { onError((e as Error).message); setPhase('testing'); }
  };

  return (
    <div className="fixed inset-0 bg-black/60 flex items-center justify-center p-4 z-50">
      <div className="w-full max-w-lg bg-surface-1 border border-surface-3 rounded-lg p-5 space-y-4 text-sm">
        <div className="flex items-center justify-between">
          <h2 className="font-semibold">Identify {fan.pwm_attr}</h2>
          {session && <span className="text-xs text-gray-400">auto-restore in {session.expires_in}s</span>}
        </div>

        {phase === 'intro' && (
          <>
            <p className="text-gray-300">
              FanManager will drive <b>{fan.pwm_attr}</b> to full speed, then you can drop it to {LOW}%.
              Listen/look for the fan that changes, and watch which RPM reading below follows it.
            </p>
            <p className="text-xs text-gray-400">
              The fan is handed back automatically when you finish, cancel, or after 2 minutes.
              Emergency cooling cancels the test.
            </p>
            <div className="flex justify-end gap-2">
              <button onClick={onClose} className="px-3 py-1.5 text-gray-400">Close</button>
              <button onClick={start} className="bg-accent hover:bg-accent-hover text-white px-3 py-1.5 rounded">Start test</button>
            </div>
          </>
        )}

        {phase !== 'intro' && (
          <>
            <div className="flex items-center gap-3">
              <span>{fan.pwm_attr} is at <b>{level}%</b></span>
              <button onClick={toggle} disabled={phase === 'saving'}
                className="bg-surface-2 hover:bg-surface-3 border border-surface-3 px-3 py-1 rounded text-xs">
                Switch to {level === HIGH ? LOW : HIGH}%
              </button>
              <span className="text-xs text-gray-500">fans take a few seconds to settle</span>
            </div>

            <table className="w-full text-xs">
              <thead className="text-gray-400">
                <tr><th className="text-left font-normal">Tach</th><th className="text-right font-normal">Before</th>
                  <th className="text-right font-normal">Now</th><th className="text-right font-normal">Change</th></tr>
              </thead>
              <tbody>
                {deltas.map(d => (
                  <tr key={d.attr} className={best?.attr === d.attr ? 'text-success font-semibold' : ''}>
                    <td>{d.attr}{d.label !== d.attr ? ` (${d.label})` : ''}</td>
                    <td className="text-right">{d.base ?? '--'}</td>
                    <td className="text-right">{d.rpm ?? '--'}</td>
                    <td className="text-right">{d.delta > 0 ? '+' : ''}{d.delta}</td>
                  </tr>
                ))}
              </tbody>
            </table>

            <div className="grid grid-cols-2 gap-2 text-xs">
              <label className="space-y-1 col-span-2">
                <span className="text-gray-400">Name this fan</span>
                <input value={name} onChange={e => setName(e.target.value)} placeholder="e.g. CPU cooler, Front intake"
                  className="w-full bg-surface-2 border border-surface-3 rounded px-2 py-1" />
              </label>
              <label className="space-y-1">
                <span className="text-gray-400">RPM reading for this fan</span>
                <select value={tach} onChange={e => { setTach(e.target.value); setTachTouched(true); }}
                  className="w-full bg-surface-2 border border-surface-3 rounded px-2 py-1">
                  <option value="">None (no RPM feedback)</option>
                  {ours.map(r => <option key={r.attr} value={r.attr}>{r.attr}{best?.attr === r.attr ? ' — responded' : ''}</option>)}
                </select>
              </label>
              <label className="space-y-1">
                <span className="text-gray-400">Min PWM %</span>
                <input type="number" min={0} max={100} value={minPwm} onChange={e => setMinPwm(Number(e.target.value))}
                  className="w-full bg-surface-2 border border-surface-3 rounded px-2 py-1" />
              </label>
            </div>
            {!best && <p className="text-xs text-warning">No tach has responded yet. If nothing changes after switching speeds, this header is probably empty.</p>}

            <div className="flex flex-wrap justify-end gap-2">
              <button onClick={cancel} className="px-3 py-1.5 text-gray-400">Cancel</button>
              <button onClick={() => confirm(true)} disabled={phase === 'saving'}
                className="px-3 py-1.5 border border-surface-3 rounded text-gray-300">Nothing connected</button>
              <button onClick={() => confirm(false)} disabled={phase === 'saving'}
                className="bg-accent hover:bg-accent-hover text-white px-3 py-1.5 rounded disabled:opacity-50">
                {phase === 'saving' ? 'Saving…' : 'Save mapping'}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
