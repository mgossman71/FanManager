export type ControlMode = 'auto' | 'manual' | 'curve';

export interface FanChannel {
  id: string;
  controller_id: string;
  pwm_attr: string;
  rpm_attr: string | null;
  name: string;
  classification: string;
  has_rpm: boolean;
  connected: boolean | null;
  fan_count: number;
  uses_hub: boolean;
  hub_fan_count: number;
  min_pwm_pct: number;
  max_pwm_pct: number;
  control_mode: ControlMode;
  curve_id: string | null;
  manual_pwm_pct: number | null;
  current_pwm_pct: number | null;
  current_rpm: number | null;
  // live-only fields (WebSocket)
  pwm_enable?: number;
  curve_status?: string;
  curve_temp?: number | null;
}

export interface TempSensor {
  sensor_attr: string;
  label: string;
  mdeg: number;
  category: string;
  controller_name?: string;
}

export interface FanCurve {
  id: string;
  name: string;
  points: { temp: number; pwm: number }[];
  temp_agg: string;
  temp_sources: string[];
  hysteresis: number;
  ramp_up_rate: number;
  ramp_down_rate: number;
  min_pwm_pct: number;
  emergency_temp: number;
  emergency_pwm: number;
  is_builtin: boolean;
}

export interface CoolingProfile {
  id: string;
  name: string;
  description: string;
  is_builtin: boolean;
  is_active: boolean;
}

export interface Controller {
  stable_id: string;
  name: string;
  driver: string;
  sysfs_path: string;
}

export interface SafetyStatus {
  emergency_active: boolean;
  emergency_reason?: string;
  emergency_auto?: boolean;
  sensor_failures: string[];
  conflicts_detected: string[];
  cpu_temp_c?: number | null;
  trip_temp_c?: number;
}

export interface RpmInput {
  controller_id: string;
  controller_name: string;
  attr: string;
  label: string;
  rpm: number | null;
}

export interface IdentifySession {
  session_id: string;
  controller_id: string;
  pwm_attr: string;
  test_pwm_pct: number;
  expires_in: number;
}

export interface LiveUpdate {
  fans: FanChannel[];
  temps: TempSensor[];
  status: SafetyStatus;
  rpms: RpmInput[];
  identification: IdentifySession[];
  ctrl_connected: boolean;
}
