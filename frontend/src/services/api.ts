import type {
  FanChannel, FanCurve, CoolingProfile, Controller,
  TempSensor, SafetyStatus,
} from '../types';

const BASE = '/api/v1';

async function request<T>(path: string, opts?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...opts?.headers },
    ...opts,
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`API ${res.status}: ${text}`);
  }
  return res.json();
}

export const api = {
  health: () => request<{ status: string }>('/health'),

  systemInfo: () => request<Record<string, string>>('/system/info'),

  discover: () => request<Controller[]>('/hardware/controllers'),
  rescan: () => request<{ controllers: Controller[] }>('/hardware/rescan', { method: 'POST' }),

  fans: {
    sync: () => request<{ created: number; updated: number }>('/fans/sync', { method: 'POST' }),
    list: () => request<FanChannel[]>('/fans'),
    get: (id: string) => request<FanChannel>(`/fans/${id}`),
    update: (id: string, data: Partial<FanChannel>) =>
      request<FanChannel>(`/fans/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
    setPwm: (id: string, valuePct: number) =>
      request<{ ok: boolean }>(`/fans/${id}/pwm`, { method: 'PUT', body: JSON.stringify({ value_pct: valuePct }) }),
    setMode: (id: string, mode: string) =>
      request<{ ok: boolean }>(`/fans/${id}/mode`, { method: 'POST', body: JSON.stringify({ mode }) }),
    restore: (id: string) =>
      request<{ ok: boolean }>(`/fans/${id}/restore`, { method: 'POST' }),
    identifyStart: (id: string, testPwm: number) =>
      request<Record<string, unknown>>(`/fans/${id}/identify/start`, { method: 'POST', body: JSON.stringify({ test_pwm_pct: testPwm }) }),
    identifySweep: (id: string, sessionId: string, testPwm: number) =>
      request<{ ok: boolean }>(`/fans/${id}/identify/sweep`, { method: 'POST', body: JSON.stringify({ session_id: sessionId, test_pwm_pct: testPwm }) }),
    identifyConfirm: (id: string, data: Record<string, unknown>) =>
      request<Record<string, unknown>>(`/fans/${id}/identify/confirm`, { method: 'POST', body: JSON.stringify(data) }),
    identifyCancel: (id: string, sessionId: string) =>
      request<{ ok: boolean }>(`/fans/${id}/identify/cancel`, { method: 'POST', body: JSON.stringify({ session_id: sessionId }) }),
  },

  curves: {
    list: () => request<FanCurve[]>('/curves'),
    create: (data: Partial<FanCurve>) =>
      request<FanCurve>('/curves', { method: 'POST', body: JSON.stringify(data) }),
    update: (id: string, data: Partial<FanCurve>) =>
      request<FanCurve>(`/curves/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
    delete: (id: string) =>
      request<{ ok: boolean }>(`/curves/${id}`, { method: 'DELETE' }),
    duplicate: (id: string) =>
      request<FanCurve>(`/curves/${id}/duplicate`, { method: 'POST' }),
  },

  profiles: {
    list: () => request<CoolingProfile[]>('/profiles'),
    activate: (id: string) =>
      request<{ ok: boolean }>(`/profiles/${id}/activate`, { method: 'POST' }),
  },

  sensors: {
    temperatures: () => request<TempSensor[]>('/sensors/temperature'),
  },

  safety: {
    status: () => request<SafetyStatus>('/safety/status'),
    emergencyOn: () => request<{ ok: boolean }>('/safety/emergency', { method: 'POST' }),
    emergencyOff: () => request<{ ok: boolean }>('/safety/emergency', { method: 'DELETE' }),
  },

  login: (username: string, password: string) =>
    request<{ token: string }>('/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) }),
};