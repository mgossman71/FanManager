import { useCallback, useEffect, useState } from 'react';
import { api, auth } from './services/api';
import { useWebSocket } from './hooks/useWebSocket';
import type { CoolingProfile, FanChannel, FanCurve, Insights, TempSensor } from './types';
import FanCard from './components/FanCard';
import IdentifyWizard from './components/IdentifyWizard';
import Login from './components/Login';
import SafetyBanner from './components/SafetyBanner';

export default function App() {
  const [token, setToken] = useState<string | null>(auth.token);
  useEffect(() => {
    const onLogout = () => setToken(null);
    window.addEventListener('fanmanager:logout', onLogout);
    return () => window.removeEventListener('fanmanager:logout', onLogout);
  }, []);
  if (!token) return <Login onLogin={setToken} />;
  return <Dashboard token={token} />;
}

function Dashboard({ token }: { token: string }) {
  const { data: live, connected } = useWebSocket(token);
  const [fans, setFans] = useState<FanChannel[]>([]);
  const [curves, setCurves] = useState<FanCurve[]>([]);
  const [profiles, setProfiles] = useState<CoolingProfile[]>([]);
  const [temps, setTemps] = useState<TempSensor[]>([]);
  const [insights, setInsights] = useState<Insights | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [identifying, setIdentifying] = useState<FanChannel | null>(null);
  const [busy, setBusy] = useState(false);

  const loadAll = useCallback(async () => {
    try {
      const [f, c, p] = await Promise.all([api.fans.list(), api.curves.list(), api.profiles.list()]);
      setFans(f); setCurves(c); setProfiles(p);
      api.sensors.temperatures().then(setTemps).catch(() => {});
      api.insights().then(setInsights).catch(() => {});
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { loadAll(); }, [loadAll]);

  // Live frames carry the DB rows merged with hardware readings; prefer them.
  const effectiveFans = live?.fans?.length ? live.fans : fans;
  const effectiveTemps = live?.temps?.length ? live.temps : temps;
  const status = live?.status;
  const emergency = !!status?.emergency_active;
  const identKeys = new Set((live?.identification ?? []).map(s => `${s.controller_id}/${s.pwm_attr}`));

  const cpuTemp = status?.cpu_temp_c ?? (() => {
    const t = effectiveTemps.find(t => t.label === 'Package id 0') ?? effectiveTemps.find(t => t.category === 'cpu' && t.mdeg > 0);
    return t ? t.mdeg / 1000 : null;
  })();

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true); setError(null);
    try { await fn(); await loadAll(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };

  const signOut = () => auth.clear();
  const insightFor = (f: FanChannel) => insights?.controllers
    .find(c => c.stable_id === f.controller_id)?.headers.find(h => h.pwm_attr === f.pwm_attr);
  const nameable = (insights?.controllers ?? []).flatMap(c => c.headers)
    .filter(h => !h.has_custom_name && (h.confidence === 'high' || h.confidence === 'medium')).length;

  return (
    <div className="min-h-screen bg-surface-0 text-gray-100">
      <header className="bg-surface-1 border-b border-surface-3 px-6 py-4">
        <div className="max-w-7xl mx-auto flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <span className="text-2xl">🌀</span>
            <div>
              <h1 className="text-lg font-bold">FanManager</h1>
              <p className="text-xs text-gray-400">Proxmox VE</p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <span className={`text-xs px-2 py-1 rounded ${connected ? 'bg-success/20 text-success' : 'bg-danger/20 text-danger'}`}>
              {connected ? '● Live' : '○ Offline'}
            </span>
            {emergency
              ? <button disabled={busy} onClick={() => act(api.safety.emergencyOff)}
                  className="text-xs px-3 py-1 rounded border border-danger text-danger hover:bg-danger/10">End emergency</button>
              : <button disabled={busy} onClick={() => { if (confirm('Run every fan at 100% until you end it?')) act(api.safety.emergencyOn); }}
                  className="text-xs px-3 py-1 rounded bg-danger/80 hover:bg-danger text-white">Emergency: all fans 100%</button>}
            <button onClick={signOut} className="text-xs text-gray-400 hover:text-gray-200">Sign out</button>
          </div>
        </div>
      </header>

      {emergency && <SafetyBanner type="emergency" msg={status?.emergency_reason} auto={status?.emergency_auto} />}
      {live && !live.ctrl_connected && <SafetyBanner type="ctrl_down" />}
      {status?.conflicts_detected?.length ? <SafetyBanner type="conflict" msg={status.conflicts_detected.join(', ')} /> : null}
      {status?.cpu_sensor_found === false
        ? <SafetyBanner type="no_cpu" />
        : status?.sensor_failures?.length ? <SafetyBanner type="sensor" msg={status.sensor_failures.join('; ')} /> : null}

      <main className="max-w-7xl mx-auto p-6 space-y-6">
        {error && (
          <div className="bg-danger/10 border border-danger/30 rounded-lg p-3 text-danger text-sm flex justify-between">
            <span>{error}</span><button onClick={() => setError(null)} className="ml-4">✕</button>
          </div>
        )}
        {loading && <div className="text-center py-12 text-gray-400">Loading hardware…</div>}

        {!loading && (
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <SummaryCard label="CPU Temp" value={cpuTemp != null ? `${cpuTemp.toFixed(1)}°C` : '--'} />
            <SummaryCard label="Fans spinning" value={`${effectiveFans.filter(f => (f.current_rpm ?? 0) > 0).length}`} />
            <SummaryCard label="Under FanManager" value={`${effectiveFans.filter(f => f.control_mode !== 'auto').length} / ${effectiveFans.length}`} />
            <SummaryCard label="Emergency trip" value={status?.trip_temp_c ? `${status.trip_temp_c}°C` : '--'} />
          </div>
        )}

        {!loading && profiles.length > 0 && effectiveFans.length > 0 && (
          <section className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-gray-400 mr-1">Profile:</span>
            {profiles.map(p => (
              <button key={p.id} disabled={busy || emergency} title={p.description}
                onClick={() => act(() => api.profiles.activate(p.id))}
                className={`text-xs px-3 py-1 rounded border ${p.is_active ? 'bg-accent border-accent text-white' : 'border-surface-3 text-gray-300 hover:bg-surface-2'} disabled:opacity-50`}>
                {p.name}
              </button>
            ))}
            <button disabled={busy || emergency}
              onClick={() => act(() => Promise.all(effectiveFans.filter(f => f.control_mode !== 'auto').map(f => api.fans.restore(f.id))))}
              className="text-xs px-3 py-1 rounded border border-surface-3 text-gray-300 hover:bg-surface-2 disabled:opacity-50">
              All back to BIOS
            </button>
          </section>
        )}

        {!loading && effectiveFans.length > 0 && (
          <section>
            <h2 className="text-lg font-semibold mb-3">Fan headers</h2>
            {insights && <BoardStrip insights={insights} nameable={nameable} busy={busy}
              onApply={() => act(api.applySuggestedNames)} />}
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {effectiveFans.map(fan => (
                <FanCard key={fan.id} fan={fan} curves={curves} insight={insightFor(fan)}
                  tachOptions={(live?.rpms ?? []).filter(r => r.controller_id === fan.controller_id).map(r => r.attr)}
                  onChanged={loadAll} onError={setError}
                  onIdentify={setIdentifying}
                  locked={fan.classification === 'monitor_only'
                    ? 'Read-only with the current driver: speed is shown but cannot be set (see README › Supported hardware).'
                    : emergency ? 'Emergency cooling active — changes apply when it ends.'
                    : identKeys.has(`${fan.controller_id}/${fan.pwm_attr}`) ? 'Identification test running on this header.' : null} />
              ))}
            </div>
          </section>
        )}

        {!loading && effectiveFans.length === 0 && (
          <div className="bg-surface-1 rounded-lg p-8 text-center">
            <p className="text-gray-400 mb-4">No fan channels configured yet.</p>
            <button disabled={busy} onClick={() => act(async () => { await api.rescan(); await api.fans.sync(); })}
              className="bg-accent hover:bg-accent-hover text-white px-4 py-2 rounded-lg text-sm">
              Scan Hardware
            </button>
          </div>
        )}

        {effectiveTemps.length > 0 && (
          <section>
            <h2 className="text-lg font-semibold mb-3">Temperatures</h2>
            <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-3">
              {effectiveTemps.filter(t => t.mdeg > 0).map(t => (
                <TempChip key={`${t.controller_name}/${t.sensor_attr}`} sensor={t} />
              ))}
            </div>
          </section>
        )}
      </main>

      {identifying && (
        <IdentifyWizard fan={identifying} rpms={live?.rpms ?? []} sessions={live?.identification ?? []}
          onError={setError} onClose={() => { setIdentifying(null); loadAll(); }} />
      )}
    </div>
  );
}

function BoardStrip({ insights, nameable, busy, onApply }:
  { insights: Insights; nameable: number; busy: boolean; onApply: () => void }) {
  const ctrl = insights.controllers[0];
  const board = [insights.board.board_vendor?.replace(/ COMPUTER INC\.?/i, ''), insights.board.board_name]
    .filter(Boolean).join(' ');
  const tachOnly = ctrl?.tach_only ?? [];
  return (
    <div className="bg-surface-1 border border-surface-3 rounded-lg p-3 mb-4 text-xs space-y-1">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-semibold text-sm">{board || 'Unknown board'}</span>
        {ctrl && <span className="text-gray-400">fan controller {ctrl.chip}</span>}
        {nameable > 0 && (
          <button disabled={busy} onClick={onApply}
            className="ml-auto bg-accent hover:bg-accent-hover text-white px-3 py-1 rounded disabled:opacity-50">
            Use suggested names ({nameable})
          </button>
        )}
      </div>
      <p className="text-gray-400">
        {ctrl?.profile
          ? <>Header names come from <b>{ctrl.profile.name}</b>{ctrl.profile.exact ? '' : ' — a close match, not verified for this exact board'}.
            {' '}Roles are also checked against your BIOS fan settings and live RPM.</>
          : <>No header map is known for this board; roles are inferred from BIOS fan settings and live RPM only.</>}
        {' '}Use <b>Identify…</b> on a card to confirm physically.
      </p>
      {tachOnly.length > 0 && (
        <p className="text-gray-500">
          Speed-only inputs (no control): {tachOnly.map(t => `${t.attr} ${t.rpm ?? '--'} RPM`).join(', ')}
          {' '}— usually CPU_OPT or a pump tach.
        </p>
      )}
    </div>
  );
}

function SummaryCard({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-surface-1 rounded-lg p-4 border border-surface-3">
      <div className="text-xs text-gray-400 mb-1">{label}</div>
      <div className="text-2xl font-bold">{value}</div>
    </div>
  );
}

function TempChip({ sensor }: { sensor: TempSensor }) {
  const celsius = sensor.mdeg / 1000;
  const color = celsius > 80 ? 'text-danger' : celsius > 65 ? 'text-warning' : 'text-success';
  return (
    <div className="bg-surface-1 rounded-lg p-3 border border-surface-3">
      <div className="text-xs text-gray-400 truncate" title={`${sensor.controller_name ?? ''} ${sensor.sensor_attr}`}>{sensor.label}</div>
      <div className={`text-lg font-semibold ${color}`}>{celsius.toFixed(1)}°C</div>
    </div>
  );
}
