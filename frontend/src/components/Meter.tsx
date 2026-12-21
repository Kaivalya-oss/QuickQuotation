/** How much of an allowance is used, with where the month is heading when that's known. */
export function Meter({ label, used, limit, forecast }: { label: string; used: number; limit: number; forecast?: number | null }) {
  const share = limit ? Math.min(100, (used / limit) * 100) : 0;
  const over = forecast != null && forecast > limit;
  const n = (v: number) => v.toLocaleString("en-IN");
  return (
    <div className="meter">
      <div className="meter-head"><strong>{label}</strong><span>{n(used)} of {n(limit)} used</span></div>
      <div className={`meter-track${over || share >= 90 ? " warn" : ""}`} role="meter" aria-label={`${label} used`} aria-valuemin={0}
        aria-valuemax={limit} aria-valuenow={Math.min(used, limit)}><span style={{ width: `${share}%` }} /></div>
      <p className="muted small">
        {n(Math.max(0, limit - used))} left
        {forecast != null && <> · about {n(forecast)} by month end{over && <span className="warn-text"> ({n(forecast - limit)} more than the allowance)</span>}</>}
      </p>
    </div>
  );
}
