import { api, currentBusinessId, type Business } from "@/lib/api";
import { saveSettings } from "../actions";

const INDUSTRIES = ["dental", "medical", "salon", "home_services", "legal", "real_estate"];

export default async function SettingsPage({ searchParams }: { searchParams: Promise<{ saved?: string; error?: string }> }) {
  const { saved, error } = await searchParams;
  const businesses = await api<Business[]>("/api/businesses");
  const id = (await currentBusinessId()) || businesses[0]?.id;
  if (!id) return <p>No business configured.</p>;
  const b = await api<Business>(`/api/businesses/${encodeURIComponent(id)}`);
  const google = await api<{ url: string }>(`/api/businesses/${encodeURIComponent(id)}/google-connect-url`);
  const json = (v: unknown) => JSON.stringify(v ?? null, null, 2);

  const text = (name: string, label: string, hint?: string) => (
    <label>
      <span>{label}</span>
      <input name={name} defaultValue={b[name] ?? ""} />
      {hint && <small>{hint}</small>}
    </label>
  );
  const num = (name: string, label: string) => (
    <label>
      <span>{label}</span>
      <input name={name} type="number" defaultValue={b[name] ?? ""} />
    </label>
  );
  const check = (name: string, label: string) => (
    <label className="check">
      <input type="checkbox" name={name} defaultChecked={!!b[name]} /> {label}
    </label>
  );
  const area = (name: string, label: string, value: string, rows = 6, hint?: string) => (
    <label className="wide">
      <span>{label}</span>
      <textarea name={name} rows={rows} defaultValue={value} />
      {hint && <small>{hint}</small>}
    </label>
  );

  return (
    <>
      <div className="page-head">
        <h1>Settings · {b.name}</h1>
      </div>
      {saved && <div className="alert ok">Saved. New calls use these settings immediately.</div>}
      {error && <div className="alert">{error}</div>}

      <section className="card">
        <h2>Calendar</h2>
        <p>
          Provider: <strong>{b.calendar_provider}</strong>{" "}
          {b.google_connected ? <span className="badge badge-booked">Google connected</span> : null}
        </p>
        <p className="small muted">
          Send this link to the business owner to connect their Google Calendar (one click, no password sharing):
        </p>
        <code className="copy">{google.url}</code>
      </section>

      <form action={saveSettings} className="card form-grid">
        <input type="hidden" name="id" value={b.id} />
        <h2 className="wide">Business</h2>
        {text("name", "Business name")}
        <label>
          <span>Industry</span>
          <select name="industry" defaultValue={b.industry}>
            {INDUSTRIES.map((i) => (
              <option key={i}>{i}</option>
            ))}
          </select>
        </label>
        {text("timezone", "Timezone", "IANA name, e.g. America/New_York, Europe/London, Asia/Karachi")}
        {text("country", "Country code", "US, CA, GB, AU, PK, IN, AE… (sets the emergency number the AI gives)")}
        {text("address", "Address")}
        {text("website", "Website")}

        <h2 className="wide">Phones & people</h2>
        {text("phone_number", "AI receptionist number (Twilio)")}
        {text("transfer_number", "Transfer to human (front desk)")}
        {text("emergency_number", "Emergency / on-call number")}
        {text("owner_name", "Owner name")}
        {text("owner_email", "Owner email (call summaries)")}
        {text("owner_phone", "Owner mobile (urgent SMS alerts)")}
        {check("owner_sms_summaries", "Also text the owner a summary after every call")}

        <h2 className="wide">Voice agent</h2>
        <label>
          <span>Mode</span>
          <select name="mode" defaultValue={b.mode}>
            <option value="always">Answer 24/7</option>
            <option value="after_hours_only">After hours only (ring office during hours)</option>
          </select>
        </label>
        {text("voice_id", "Voice ID (optional override)")}
        {area("greeting", "Custom greeting (optional)", b.greeting ?? "", 2)}
        {area("custom_instructions", "Extra instructions for the AI", b.custom_instructions ?? "", 4,
          "e.g. 'We do not take walk-ins. Always mention our new-patient special.'")}
        {area("languages", "Languages (JSON)", json(b.languages), 1, 'e.g. ["en"], ["en","es"] or ["en","ur"] (Urdu) — 2+ enables auto language detection')}
        {check("record_calls", "Record calls (plays a recording notice)")}
        {check("personalize_returning_callers", "Greet returning callers by name")}

        <h2 className="wide">Scheduling</h2>
        {num("slot_duration_min", "Default appointment length (min)")}
        {num("slot_interval_min", "Slot interval (min)")}
        {num("buffer_min", "Buffer between appointments (min)")}
        {num("min_notice_min", "Minimum notice (min)")}
        {num("max_days_ahead", "Book up to N days ahead")}
        {num("avg_appointment_value", "Average appointment value ($)")}
        {area("business_hours", "Business hours (JSON)", json(b.business_hours), 9)}
        {area("holidays", "Closed dates (JSON)", json(b.holidays), 2)}
        {area("services", "Services (JSON)", json(b.services), 8, "[{name, duration_min, price}]")}
        {area("faqs", "FAQs (JSON)", json(b.faqs), 8, "[{q, a}] — the AI only states facts from here")}

        <h2 className="wide">Reminders & CRM</h2>
        {check("reminders_enabled", "Send SMS reminders")}
        {num("reminder_hours_before", "Reminder hours before")}
        {check("reminder_call_enabled", "Also place an AI reminder call (unconfirmed appointments)")}
        {text("crm_webhook_url", "CRM webhook URL (Zapier / Make / n8n)")}

        <div className="wide">
          <button className="btn btn-primary">Save settings</button>
        </div>
      </form>
    </>
  );
}
