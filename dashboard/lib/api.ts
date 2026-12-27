import "server-only";
import { cookies } from "next/headers";

const BASE = (process.env.BACKEND_URL || "http://localhost:8000").replace(/\/$/, "");
const KEY = process.env.BACKEND_API_KEY || "";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T = any>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", "X-API-Key": KEY, ...(init.headers || {}) },
    cache: "no-store",
  });
  if (!res.ok) throw new ApiError(res.status, `${res.status} ${await res.text()}`);
  return res.json() as Promise<T>;
}

export function backendUrl(path: string) {
  return `${BASE}${path}`;
}

export const apiKey = () => KEY;

/** Selected business (agency mode: one dashboard, many clients). */
export async function currentBusinessId(): Promise<string | undefined> {
  const c = await cookies();
  return c.get("biz")?.value || undefined;
}

export async function bizQuery(prefix = "?"): Promise<string> {
  const id = await currentBusinessId();
  return id ? `${prefix}business_id=${encodeURIComponent(id)}` : "";
}

export type Call = {
  id: string;
  business_id: string;
  direction: string;
  customer_phone: string | null;
  customer_name: string | null;
  started_at: string | null;
  ended_at: string | null;
  duration_seconds: number | null;
  ended_reason: string | null;
  status: string;
  outcome: string | null;
  tags: string[];
  after_hours: boolean;
  summary: string | null;
  transcript?: string | null;
  messages?: { role: string; message?: string; content?: string; time?: number }[] | null;
  recording_url: string | null;
  cost: number | null;
  structured_data: Record<string, unknown> | null;
  success_evaluation: string | null;
  sentiment: string | null;
  created_at: string;
};

export type Appointment = {
  id: string;
  name: string;
  phone: string;
  reason: string | null;
  service: string | null;
  start_time: string;
  end_time: string;
  status: string;
  confirmed: boolean;
  source: string;
  call_id: string | null;
};

export type Message = {
  id: string;
  name: string;
  phone: string;
  message: string;
  urgent: boolean;
  status: string;
  channel: string;
  call_id: string | null;
  created_at: string;
};

export type Business = Record<string, any> & { id: string; name: string; timezone: string };

export type Stats = {
  business: { id: string; name: string; timezone: string };
  days: number;
  total_calls: number;
  by_outcome: Record<string, number>;
  booked: number;
  booking_rate: number;
  after_hours_calls: number;
  transferred: number;
  messages_taken: number;
  total_minutes: number;
  avg_duration_sec: number;
  total_cost: number;
  estimated_revenue: number;
  upcoming_appointments: number;
  open_messages: number;
  calls_per_day: { date: string; calls: number }[];
};
