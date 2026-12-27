"use server";

import { cookies } from "next/headers";
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { api } from "@/lib/api";

export async function selectBusiness(formData: FormData) {
  const id = String(formData.get("business_id") || "");
  (await cookies()).set("biz", id, { httpOnly: true, sameSite: "lax", path: "/" });
  revalidatePath("/", "layout");
}

export async function cancelAppointment(formData: FormData) {
  await api(`/api/appointments/${encodeURIComponent(String(formData.get("id")))}/cancel`, { method: "POST" });
  revalidatePath("/appointments");
}

export async function markAppointment(formData: FormData) {
  const id = encodeURIComponent(String(formData.get("id")));
  const status = encodeURIComponent(String(formData.get("status")));
  await api(`/api/appointments/${id}/status?status=${status}`, { method: "POST" });
  revalidatePath("/appointments");
}

export async function resolveMessage(formData: FormData) {
  await api(`/api/messages/${encodeURIComponent(String(formData.get("id")))}/resolve`, { method: "POST" });
  revalidatePath("/messages");
}

const JSON_FIELDS = ["services", "faqs", "business_hours", "holidays", "languages"];
const BOOL_FIELDS = ["record_calls", "reminders_enabled", "reminder_call_enabled", "owner_sms_summaries", "personalize_returning_callers"];
const INT_FIELDS = ["slot_duration_min", "slot_interval_min", "buffer_min", "min_notice_min", "max_days_ahead", "reminder_hours_before"];

export async function saveSettings(formData: FormData) {
  const id = String(formData.get("id"));
  const payload: Record<string, unknown> = {};
  for (const [k, v] of formData.entries()) {
    if (k === "id" || k.startsWith("$")) continue;
    const s = String(v);
    if (JSON_FIELDS.includes(k)) {
      try {
        payload[k] = JSON.parse(s);
      } catch {
        redirect(`/settings?error=${encodeURIComponent(`Invalid JSON in ${k}`)}`);
      }
    } else if (INT_FIELDS.includes(k)) payload[k] = parseInt(s, 10);
    else if (k === "avg_appointment_value") payload[k] = parseFloat(s);
    else payload[k] = s.trim() === "" ? null : s.trim();
  }
  for (const k of BOOL_FIELDS) payload[k] = formData.get(k) === "on";
  try {
    await api(`/api/businesses/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(payload) });
  } catch (e) {
    redirect(`/settings?error=${encodeURIComponent((e as Error).message.slice(0, 200))}`);
  }
  revalidatePath("/settings");
  redirect("/settings?saved=1");
}
