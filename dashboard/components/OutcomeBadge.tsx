import { OUTCOMES } from "@/lib/format";

export function OutcomeBadge({ outcome }: { outcome: string | null }) {
  const key = outcome || "in-progress";
  return <span className={`badge badge-${key}`}>{OUTCOMES[key] || (outcome ? outcome : "In progress")}</span>;
}
