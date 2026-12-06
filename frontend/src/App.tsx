import { useCallback, useEffect, useState } from 'react';
import { api } from './services/api';
import { useWebSocket } from './hooks/useWebSocket';
import type { FanChannel, FanCurve, TempSensor, Controller } from './types';
import FanCard from './components/FanCard';
import SafetyBanner from './components/SafetyBanner';

export default function App() {
  const { data: live, connected } = useWebSocket();
  const [fans, setFans] = useState<FanChannel[]>([]);
  const [curves, setCurves] = useState<FanCurve[]>([]);
  const [temps, setTemps] = useState<TempSensor[]>([]);
  const [controllers, setControllers] = useState<Controller[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    try {
      const [f, c, t, ctrl] = await Promise.all([
        api.fans.list(), api.curves.list(), api.sensors.temperatures(), api.discover(),
      ]);
      setFans(f); setCurves(c); setTemps(t); setControllers(ctrl);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { loadAll(); }, [loadAll]);

  // Merge live data
  const effectiveFans = live?.fans?.length ? live.fans : fans;
  const effectiveTemps = live?.temps?.length ? live.temps : temps;

  const cpuTemp = effectiveTemps.find(t => t.category === 'cpu' || t.label.includes('Package'));

  return (
    <div className="min-h-screen bg-surface-0 text-gray-100">
      {/* Header */}
      <header className="bg-surface-1 border-b border-surface-3 px-6 py-4">
        <div className="max-w-7xl mx-auto flex items-center justify-between">
          <div className="flex items-center gap-3">
            <span className="text-2xl">🌀</span>
            <div>
              <h1 className="text-lg font-bold">FanManager</h1>
              <p className="text-xs text-gray-400">Proxmox VE</p>
            </div>
          </div>
          <div className="flex items-center gap-4">
            {controllers.map(c => (
              <span key={c.stable_id} className="text-xs bg-surface-2 px-2 py-1 rounded">
                {c.name}
              </span>
            ))}
            <span className={`text-xs px-2 py-1 rounded ${connected ? 'bg-success/20 text-success' : 'bg-danger/20 text-danger'}`}>
              {connected ? '● Live' : '○ Offline'}
            </span>
          </div>
        </div>
      </header>

      {/* Safety banner */}
      {live?.status?.emergency_active && <SafetyBanner type="emergency" />}
      {live?.status?.conflicts_detected?.length ? <SafetyBanner type="conflict" msg={live.status.conflicts_detected.join(', ')} /> : null}

      {/* Main content */}
      <main className="max-w-7xl mx-auto p-6 space-y-6">
        {error && <div className="bg-danger/10 border border-danger/30 rounded-lg p-4 text-danger text-sm">{error}</div>}
        {loading && <div className="text-center py-12 text-gray-400">Loading hardware...</div>}

        {/* Summary cards */}
        {!loading && (
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <SummaryCard label="CPU Temp" value={cpuTemp ? `${(cpuTemp.mdeg / 1000).toFixed(1)}°C` : '--'} />
            <SummaryCard label="Fans" value={`${effectiveFans.filter(f => f.connected !== false).length}`} />
            <SummaryCard label="Sensors" value={`${effectiveTemps.length}`} />
            <SummaryCard label="Controllers" value={`${controllers.length}`} />
          </div>
        )}

        {/* Fan channels */}
        {!loading && effectiveFans.length > 0 && (
          <section>
            <h2 className="text-lg font-semibold mb-3">Fan Channels</h2>
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {effectiveFans.map(fan => (
                <FanCard key={fan.id} fan={fan} curves={curves} onRefresh={loadAll} />
              ))}
            </div>
          </section>
        )}

        {/* No fans yet */}
        {!loading && effectiveFans.length === 0 && (
          <div className="bg-surface-1 rounded-lg p-8 text-center">
            <p className="text-gray-400 mb-4">No fan channels configured yet.</p>
            <button onClick={async () => { await api.rescan(); await api.fans.sync(); loadAll(); }}
              className="bg-accent hover:bg-accent-hover text-white px-4 py-2 rounded-lg text-sm">
              Scan Hardware
            </button>
          </div>
        )}

        {/* Temperatures */}
        {effectiveTemps.length > 0 && (
          <section>
            <h2 className="text-lg font-semibold mb-3">Temperatures</h2>
            <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-3">
              {effectiveTemps.map((t, i) => (
                <TempChip key={i} sensor={t} />
              ))}
            </div>
          </section>
        )}
      </main>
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
      <div className="text-xs text-gray-400 truncate">{sensor.label}</div>
      <div className={`text-lg font-semibold ${color}`}>{celsius.toFixed(1)}°C</div>
    </div>
  );
}