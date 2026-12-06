import type {
  FanChannel, FanCurve, CoolingProfile, Controller,
  TempSensor, SafetyStatus, ControlMode, Insights,
} from '../types';

const BASE = '/api/v1';
const TOKEN_KEY = 'fanmanager.token';

export const auth = {
  get token(): string | null { return localStorage.getItem(TOKEN_KEY); },
  set(token: string) { localStorage.setItem(TOKEN_KEY, token); },
  clear() {
    localStorage.removeItem(TOKEN_KEY);
    window.dispatchEvent(new Event('fanmanager:logout'));
  },
};

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function request<T>(path: string, opts: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  if (auth.token) headers.Authorization = `Bearer ${auth.token}`;
  const res = await fetch(`${BASE}${path}`, { ...opts, headers: { ...headers, ...(opts.headers as Record<string, string>) } });
  if (res.status === 401 && path !== '/auth/login') {
    auth.clear();
    throw new ApiError(401, 'Session expired — please sign in again');
  }
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const body = await res.json();
      msg = typeof body.detail === 'string' ? body.detail
        : Array.isArray(body.detail) ? body.detail.map((d: { msg: string }) => d.msg).join('; ')
        : JSON.stringify(body);
    } catch { /* not JSON */ }
    throw new ApiError(res.status, msg);
  }
  return res.json();
}

const json = (method: string, body?: unknown): RequestInit =>
  ({ method, body: body === undefined ? undefined : JSON.stringify(body) });

export const api = {
  login: (username: string, password: string) =>
    request<{ token: string }>('/auth/login', json('POST', { username, password })),

  discover: () => request<Controller[]>('/hardware/controllers'),
  rescan: () => request<{ controllers: Controller[] }>('/hardware/rescan', json('POST')),
  insights: () => request<Insights>('/hardware/insights'),
  applySuggestedNames: () =>
    request<{ renamed: { pwm_attr: string; name: string }[] }>('/hardware/insights/apply-names', json('POST')),

  fans: {
    sync: () => request<{ created: number; updated: number }>('/fans/sync', json('POST')),
    list: () => request<FanChannel[]>('/fans'),
    update: (id: string, data: Partial<FanChannel>) =>
      request<FanChannel>(`/fans/${id}`, json('PATCH', data)),
    setPwm: (id: string, valuePct: number) =>
      request<FanChannel>(`/fans/${id}/pwm`, json('PUT', { value_pct: valuePct })),
    setMode: (id: string, mode: ControlMode, extra: { pwm_pct?: number; curve_id?: string } = {}) =>
      request<FanChannel>(`/fans/${id}/mode`, json('POST', { mode, ...extra })),
    restore: (id: string) => request<FanChannel>(`/fans/${id}/restore`, json('POST')),
    identifyStart: (id: string, testPwm: number) =>
      request<{ session_id: string; expires_in: number; test_pwm_pct: number }>(
        `/fans/${id}/identify/start`, json('POST', { test_pwm_pct: testPwm })),
    identifySweep: (id: string, sessionId: string, testPwm: number) =>
      request<{ ok: boolean }>(`/fans/${id}/identify/sweep`, json('POST', { session_id: sessionId, test_pwm_pct: testPwm })),
    identifyConfirm: (id: string, data: {
      session_id: string; name: string; rpm_attr: string | null; min_pwm_pct?: number;
      classification?: string; connected?: boolean;
    }) => request<{ ok: boolean }>(`/fans/${id}/identify/confirm`, json('POST', data)),
    identifyCancel: (id: string, sessionId: string) =>
      request<{ ok: boolean }>(`/fans/${id}/identify/cancel`, json('POST', { session_id: sessionId })),
  },

  curves: {
    list: () => request<FanCurve[]>('/curves'),
  },

  profiles: {
    list: () => request<CoolingProfile[]>('/profiles'),
    activate: (id: string) => request<{ ok: boolean; channels: number }>(`/profiles/${id}/activate`, json('POST')),
  },

  sensors: {
    temperatures: () => request<TempSensor[]>('/sensors/temperature'),
  },

  safety: {
    status: () => request<SafetyStatus>('/safety/status'),
    emergencyOn: () => request<{ ok: boolean }>('/safety/emergency', json('POST')),
    emergencyOff: () => request<{ ok: boolean }>('/safety/emergency', json('DELETE')),
  },
};
