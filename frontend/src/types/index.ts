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
  control_mode: string;
  curve_id: string | null;
  current_pwm_pct: number | null;
  current_rpm: number | null;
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
  sensor_failures: string[];
  conflicts_detected: string[];
}

export interface LiveUpdate {
  fans: FanChannel[];
  temps: TempSensor[];
  status: SafetyStatus;
}