import { useState } from 'react';
import { api, auth } from '../services/api';

export default function Login({ onLogin }: { onLogin: (token: string) => void }) {
  const [username, setUsername] = useState('admin');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const { token } = await api.login(username, password);
      auth.set(token);
      onLogin(token);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-screen bg-surface-0 text-gray-100 flex items-center justify-center p-6">
      <form onSubmit={submit} className="w-full max-w-sm bg-surface-1 border border-surface-3 rounded-lg p-6 space-y-4">
        <div className="flex items-center gap-3">
          <span className="text-2xl">🌀</span>
          <div>
            <h1 className="text-lg font-bold">FanManager</h1>
            <p className="text-xs text-gray-400">Sign in to control fans</p>
          </div>
        </div>
        <label className="block space-y-1 text-sm">
          <span className="text-gray-400">Username</span>
          <input value={username} onChange={e => setUsername(e.target.value)} autoComplete="username"
            className="w-full bg-surface-2 border border-surface-3 rounded px-3 py-2" />
        </label>
        <label className="block space-y-1 text-sm">
          <span className="text-gray-400">Password</span>
          <input type="password" value={password} onChange={e => setPassword(e.target.value)} autoFocus
            autoComplete="current-password" className="w-full bg-surface-2 border border-surface-3 rounded px-3 py-2" />
        </label>
        {error && <p className="text-danger text-sm">{error}</p>}
        <button disabled={busy || !password}
          className="w-full bg-accent hover:bg-accent-hover disabled:opacity-50 text-white rounded py-2 text-sm font-semibold">
          {busy ? 'Signing in…' : 'Sign in'}
        </button>
        <p className="text-xs text-gray-500">Forgot it? On the host run <code>fanmanager-passwd</code>.</p>
      </form>
    </div>
  );
}
